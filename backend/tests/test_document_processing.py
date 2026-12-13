from unittest.mock import patch

import pymupdf
import pytest
from qdrant_client.http.exceptions import ResponseHandlingException

from sqlalchemy import select, func

from app.chunking.text_chunker import TextChunker
from app.models import Document, DocumentPage, DocumentChunk
from app.api.routes import documents as documents_route


@pytest.fixture
def vector_store():
    with patch("app.services.document_indexer.QdrantService", autospec=True) as service:
        vector_store = service.return_value
        vector_store.upsert_chunks.side_effect = lambda *, chunks, workspace_id, verify_owner: len(chunks)
        yield vector_store


def create_test_pdf(path):
    """Generate a real two-page PDF for integration testing."""
    pdf = pymupdf.open()

    for page_number in range(1, 3):
        page = pdf.new_page()

        text = (
            f"Research findings on page {page_number}. "
            + " ".join(
                ["research evidence methodology analysis"] * 200
            )
        )

        page.insert_textbox(
            pymupdf.Rect(40, 40, 550, 800),
            text,
            fontsize=8,
        )

    pdf.save(path)
    pdf.close()


@pytest.mark.parametrize(
    ("fault", "status_code", "state", "public_error"),
    [
        ("pdf", 422, "failed", "PDF extraction failed."),
        ("vector", 503, "index_failed", "Document extraction succeeded, but vector indexing failed."),
        ("internal", 500, "index_failed", "Document extraction succeeded, but vector indexing failed."),
    ],
)
def test_processing_errors_redact_responses_storage_and_warnings(
    client, db_session, current_workspace, tmp_path, monkeypatch, vector_store,
    caplog, fault, status_code, state, public_error,
):
    marker = "synthetic-document-dependency-marker"
    monkeypatch.setattr(documents_route, "UPLOAD_DIR", tmp_path)
    path = tmp_path / "synthetic.pdf"
    create_test_pdf(path)
    document = Document(
        workspace_id=current_workspace.id, filename=path.name, storage_key=path.name,
        content_type="application/pdf", size_bytes=path.stat().st_size,
        checksum_sha256="synthetic-checksum", status="uploaded",
    )
    db_session.add(document)
    db_session.commit()

    if fault == "pdf":
        def fail_pdf(*args, **kwargs):
            raise pymupdf.FileDataError(marker)
        monkeypatch.setattr(pymupdf, "open", fail_pdf)
    elif fault == "vector":
        vector_store.upsert_chunks.side_effect = ResponseHandlingException(RuntimeError(marker))
    else:
        vector_store.upsert_chunks.side_effect = ValueError(marker)

    response = client.post(f"/api/v1/documents/{document.id}/process")
    db_session.refresh(document)
    listing = client.get("/api/v1/documents")
    assert listing.status_code == 200
    assert marker not in response.text and marker not in (document.extraction_error or ""), (
        response.status_code, response.text, document.extraction_error,
    )
    assert response.status_code == status_code
    expected = "Internal Server Error" if status_code == 500 else public_error
    assert (response.text if status_code == 500 else response.json()["detail"]) == expected
    assert document.status == state
    assert document.extraction_error == listing.json()[0]["extraction_error"] == public_error
    assert "exception=" in caplog.text
    assert marker not in caplog.text and "Research findings" not in caplog.text


def test_document_listing_redacts_historical_errors_without_rewriting_records(
    client, db_session, current_workspace,
):
    marker = "synthetic-retained-error-marker"
    document = Document(
        workspace_id=current_workspace.id, filename="synthetic.pdf", storage_key="synthetic.pdf",
        content_type="application/pdf", size_bytes=100, checksum_sha256="synthetic-checksum",
        status="index_failed", extraction_error=marker,
    )
    db_session.add(document)
    db_session.commit()

    response = client.get("/api/v1/documents")
    assert response.status_code == 200
    assert marker not in response.text
    assert response.json()[0]["extraction_error"] == (
        "Document extraction succeeded, but vector indexing failed."
    )
    db_session.refresh(document)
    assert document.extraction_error == marker


def test_document_processing_and_reprocessing(
    client,
    db_session,
    current_workspace,
    tmp_path,
    monkeypatch,
    vector_store,
):
    # Use temporary storage instead of real uploaded PDFs.
    monkeypatch.setattr(
        documents_route,
        "UPLOAD_DIR",
        tmp_path,
    )

    pdf_path = tmp_path / "integration-test.pdf"
    create_test_pdf(pdf_path)

    document = Document(
        workspace_id=current_workspace.id,
        filename="integration-test.pdf",
        content_type="application/pdf",
        size_bytes=pdf_path.stat().st_size,
        checksum_sha256="test-checksum",
        storage_key=pdf_path.name,
        status="uploaded",
    )

    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)

    # First processing request.
    response = client.post(
        f"/api/v1/documents/{document.id}/process"
    )

    assert response.status_code == 200

    result = response.json()

    assert result["status"] == "processed"
    assert result["page_count"] == 2
    assert result["chunk_count"] > 0

    # Verify pages and chunks were persisted.
    page_count = db_session.scalar(
        select(func.count())
        .select_from(DocumentPage)
        .where(DocumentPage.document_id == document.id)
    )

    chunk_count = db_session.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
    )

    assert page_count == 2
    assert chunk_count == result["chunk_count"]

    # Verify chunk page references are valid.
    chunks = db_session.scalars(
        select(DocumentChunk).where(
            DocumentChunk.document_id == document.id
        )
    ).all()

    assert all(chunk.page_start >= 1 for chunk in chunks)
    assert all(chunk.page_end <= 2 for chunk in chunks)
    assert all(chunk.page_start <= chunk.page_end for chunk in chunks)

    # Process the same document again.
    second_response = client.post(
        f"/api/v1/documents/{document.id}/process"
    )

    assert second_response.status_code == 200

    # Reprocessing must not create duplicate pages or chunks.
    new_page_count = db_session.scalar(
        select(func.count())
        .select_from(DocumentPage)
        .where(DocumentPage.document_id == document.id)
    )

    new_chunk_count = db_session.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
    )

    assert new_page_count == page_count
    assert new_chunk_count == chunk_count
    assert vector_store.upsert_chunks.call_count == 2


def test_chunking_failure_preserves_existing_data(
    client,
    db_session,
    current_workspace,
    tmp_path,
    monkeypatch,
    vector_store,
):
    monkeypatch.setattr(
        documents_route,
        "UPLOAD_DIR",
        tmp_path,
    )

    pdf_path = tmp_path / "rollback-test.pdf"
    create_test_pdf(pdf_path)

    document = Document(
        workspace_id=current_workspace.id,
        filename="rollback-test.pdf",
        content_type="application/pdf",
        size_bytes=pdf_path.stat().st_size,
        checksum_sha256="rollback-test-checksum",
        storage_key=pdf_path.name,
        status="uploaded",
    )

    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)

    # First processing succeeds.
    response = client.post(
        f"/api/v1/documents/{document.id}/process"
    )

    assert response.status_code == 200

    original_pages = db_session.scalar(
        select(func.count())
        .select_from(DocumentPage)
        .where(DocumentPage.document_id == document.id)
    )

    original_chunks = db_session.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
    )

    assert original_pages == 2
    assert original_chunks > 0

    # Force chunk generation to fail on reprocessing.
    with patch.object(
        TextChunker,
        "chunk_pages",
        side_effect=RuntimeError("Simulated chunking failure"),
    ):
        failed_response = client.post(
            f"/api/v1/documents/{document.id}/process"
        )

    assert failed_response.status_code == 500

    # Previous records must survive the rollback.
    remaining_pages = db_session.scalar(
        select(func.count())
        .select_from(DocumentPage)
        .where(DocumentPage.document_id == document.id)
    )

    remaining_chunks = db_session.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
    )

    assert remaining_pages == original_pages
    assert remaining_chunks == original_chunks
    vector_store.upsert_chunks.assert_called_once()


