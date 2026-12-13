import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from qdrant_client.http.exceptions import ApiException
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_workspace
from app.db.session import get_db
from app.chunking.section_classifier import SectionClassifier
from app.chunking.text_chunker import TextChunker
from app.models import Document, DocumentPage, DocumentChunk, Workspace
from app.models.document import WORKSPACE_CHECKSUM_CONSTRAINT
from app.schemas.document import (
    DOCUMENT_INDEXING_FAILURE,
    PDF_EXTRACTION_FAILURE,
    DocumentResponse,
)
from app.services.document_indexer import (
    DocumentIndexer,
    DocumentIndexingError,
)
from app.services.document_ownership import (
    DocumentBusyError,
    DocumentOwnershipLostError,
    document_writer,
)
from app.services.document_storage import (
    MAX_FILE_SIZE,
    UPLOAD_DIR,
    UnsafeStorageKeyError,
    calculate_sha256,
    delete_pdf,
    new_storage_key,
    publish_pdf,
    validate_pdf_path,
)
from app.services.pdf_extractor import (
    extract_pdf_text,
    PDFExtractionError,
)
from app.vector_store.qdrant_service import QdrantService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["Documents"])


@router.get("", response_model=list[DocumentResponse])
def list_documents(
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(Document)
        .where(Document.workspace_id == workspace.id)
        .order_by(Document.created_at.desc(), Document.id.desc())
    ).all()


@router.post(
    "/upload",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are accepted.")

    if file.content_type not in (
        "application/pdf",
        "application/octet-stream",
    ):
        raise HTTPException(400, "Invalid content type.")

    try:
        content = await file.read(MAX_FILE_SIZE + 1)

        if not content:
            raise HTTPException(400, "Uploaded file is empty.")

        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(413, "PDF exceeds the 20 MB limit.")

        if not content.startswith(b"%PDF-"):
            raise HTTPException(400, "Invalid PDF signature.")

        document = Document(
            workspace_id=workspace.id,
            filename=file.filename,
            content_type="application/pdf",
            size_bytes=len(content),
            checksum_sha256=calculate_sha256(content),
            storage_key=new_storage_key(),
            status="uploaded",
        )
        db.add(document)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            diagnostic = getattr(exc.orig, "diag", None)
            postgres_conflict = getattr(diagnostic, "constraint_name", None) == WORKSPACE_CHECKSUM_CONSTRAINT
            sqlite_conflict = (
                getattr(exc.orig, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_UNIQUE"
                and str(exc.orig) == "UNIQUE constraint failed: documents.workspace_id, documents.checksum_sha256"
            )
            if postgres_conflict or sqlite_conflict:
                raise HTTPException(409, "This PDF already exists in this workspace.") from exc
            raise

        storage_key = document.storage_key
        try:
            publish_pdf(storage_key, content)
        except Exception:
            db.rollback()
            raise

        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            if not exc.connection_invalidated:
                delete_pdf(storage_key)
            raise
        except Exception:
            db.rollback()
            # A commit whose acknowledgement was lost may still own this file.
            # Leave it for reconciliation rather than unlinking a committed upload.
            logger.warning("Upload commit outcome uncertain storage_key=%s", storage_key)
            raise

        db.refresh(document)
        return document

    finally:
        await file.close()


@router.post("/{document_id}/process")
def process_document(
    document_id: int,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    workspace_id = workspace.id
    if not db.scalar(select(Document.id).where(
        Document.id == document_id, Document.workspace_id == workspace_id,
    )):
        raise HTTPException(404, "Document not found.")

    try:
        with document_writer(db, document_id) as (writer, verify_owner):
            return _process_document(writer, workspace_id, document_id, verify_owner)
    except DocumentBusyError as exc:
        raise HTTPException(409, "Document processing is already in progress. Retry later.") from exc
    except DocumentOwnershipLostError as exc:
        raise HTTPException(503, "Document processing ownership was lost. Retry later.") from exc


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_document(
    document_id: int,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    workspace_id = workspace.id
    scope = (Document.id == document_id, Document.workspace_id == workspace_id)
    if db.scalar(select(Document.id).where(*scope)) is None:
        raise HTTPException(404, "Document not found.")

    try:
        with document_writer(db, document_id) as (writer, verify_owner):
            document = writer.scalar(select(Document).where(*scope))
            if document is None:
                raise HTTPException(404, "Document not found.")
            storage_key = document.storage_key
            validate_pdf_path(storage_key)

            if document.status != "deleting":
                _set_processing_state(writer, workspace_id, document_id, "deleting", revision=True)
            else:
                writer.commit()

            verify_owner()
            vector_store = QdrantService()
            try:
                point_ids = vector_store.stale_document_point_ids(document_id, workspace_id, set())
                verify_owner()
                vector_store.remove_points(point_ids)
                vector_store.confirm_document_absent(document_id, workspace_id)
            finally:
                vector_store.client.close()

            verify_owner()
            delete_pdf(storage_key)
            verify_owner()
            writer.execute(delete(Document).where(*scope))
            writer.commit()
    except DocumentBusyError as exc:
        raise HTTPException(409, "Document operation is already in progress. Retry later.") from exc
    except UnsafeStorageKeyError as exc:
        raise HTTPException(409, "Stored PDF path requires reconciliation before removal.") from exc
    except (ApiException, DocumentOwnershipLostError, OSError, SQLAlchemyError) as exc:
        logger.warning("Document deletion interrupted document_id=%s exception=%s", document_id, type(exc).__name__)
        raise HTTPException(503, "Document deletion could not be completed. Refresh and retry.") from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _set_processing_state(db, workspace_id, document_id, state, *, error=None, revision=False):
    db.execute(
        update(Document)
        .where(Document.id == document_id, Document.workspace_id == workspace_id)
        .values(status=state, extraction_error=error)
    )
    if revision:
        db.execute(
            update(Workspace).where(Workspace.id == workspace_id)
            .values(corpus_revision=Workspace.corpus_revision + 1)
        )
    db.commit()


def _process_document(db, workspace_id, document_id, verify_owner):
    document = db.scalar(select(Document).where(
        Document.id == document_id, Document.workspace_id == workspace_id,
    ))
    if document is None:
        raise HTTPException(404, "Document not found.")
    if document.status == "deleting":
        raise HTTPException(409, "Document deletion is pending. Retry deletion.")

    filename = document.filename
    upload_root = UPLOAD_DIR.resolve()
    file_path = (upload_root / document.storage_key).resolve()
    _set_processing_state(db, workspace_id, document_id, "indexing", revision=True)

    if not file_path.is_relative_to(upload_root) or not file_path.is_file():
        _set_processing_state(db, workspace_id, document_id, "failed", error=PDF_EXTRACTION_FAILURE)
        if not file_path.is_relative_to(upload_root):
            raise HTTPException(400, "Invalid document storage path.")
        raise HTTPException(404, "Stored PDF file not found.")

    try:
        result = extract_pdf_text(file_path)
    except PDFExtractionError as exc:
        verify_owner()
        _set_processing_state(db, workspace_id, document_id, "failed", error=PDF_EXTRACTION_FAILURE)
        logger.warning(
            "Document processing failed document_id=%s stage=extraction exception=%s",
            document_id, type(exc.__cause__ or exc).__name__,
        )
        raise HTTPException(422, PDF_EXTRACTION_FAILURE) from exc

    annotated_pages = SectionClassifier().annotate_pages(result["pages"])
    chunks = TextChunker(chunk_size=500, chunk_overlap=75).chunk_pages(annotated_pages)
    pages = [
        DocumentPage(
            document_id=document_id, page_number=page["page_number"],
            text=page["text"], char_count=len(page["text"]),
        )
        for page in result["pages"]
    ]
    replacement = [
        DocumentChunk(
            document_id=document_id, chunk_index=chunk.chunk_index, text=chunk.text,
            token_count=chunk.token_count, page_start=chunk.page_start, page_end=chunk.page_end,
            section=chunk.section, retrievable=chunk.retrievable,
        )
        for chunk in chunks
    ]

    verify_owner()
    db.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
    db.add_all(pages + replacement)
    db.flush()
    # The indexer gets the exact staged identities with no SQL transaction open.
    for chunk in replacement:
        db.expunge(chunk)
    db.commit()

    try:
        verify_owner()
        indexed_count = DocumentIndexer().index_document(
            chunks=replacement, document_id=document_id, workspace_id=workspace_id,
            verify_owner=verify_owner,
        )
    except DocumentOwnershipLostError:
        raise
    except Exception as exc:
        db.rollback()
        verify_owner()
        _set_processing_state(db, workspace_id, document_id, "index_failed", error=DOCUMENT_INDEXING_FAILURE)
        logger.warning(
            "Document processing failed document_id=%s stage=indexing exception=%s",
            document_id, type(exc.__cause__ or exc).__name__,
        )
        if not isinstance(exc, DocumentIndexingError):
            raise
        raise HTTPException(503, DOCUMENT_INDEXING_FAILURE) from exc

    verify_owner()
    needs_ocr = result["total_characters"] == 0
    final_state = "needs_ocr" if needs_ocr else "processed"
    _set_processing_state(db, workspace_id, document_id, final_state, revision=not needs_ocr)
    return {
        "document_id": document_id,
        "filename": filename,
        "status": final_state,
        "page_count": result["page_count"],
        "total_characters": result["total_characters"],
        "chunk_count": len(chunks),
        "indexed_count": indexed_count,
        "message": (
            "No extractable text found. OCR is required." if needs_ocr
            else "PDF extraction, chunking, and vector indexing completed."
        ),
    }
