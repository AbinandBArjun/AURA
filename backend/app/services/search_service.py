import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentChunk, Workspace
from app.retrieval.bm25_retriever import BM25Retriever
from app.retrieval.cross_encoder_reranker import CrossEncoderReranker
from app.retrieval.rrf_fusion import RRFFusion
from app.vector_store.qdrant_service import QdrantService

logger = logging.getLogger(__name__)

class WorkspaceNotFoundError(ValueError):
    """Raised when the workspace selected for retrieval no longer exists."""


class EmptySearchQueryError(ValueError):
    """Raised when the query contains no searchable text."""


class SearchService:
    CANDIDATE_LIMIT = 20
    VALID_MODES = {"dense", "hybrid", "hybrid_rerank"}

    def __init__(
        self,
        qdrant_service=None,
        bm25_retriever=None,
        rrf_fusion=None,
        reranker=None,
        *,
        physical_chunk_id=None,
    ):
        self.qdrant_service = qdrant_service or QdrantService()
        self.bm25_retriever = bm25_retriever or BM25Retriever()
        self.rrf_fusion = rrf_fusion or RRFFusion(k=60)
        self.reranker = reranker or CrossEncoderReranker()
        self.physical_chunk_id = physical_chunk_id or (lambda row: row.get("chunk_id"))

    def _eligible(self, db: Session, workspace_id: int, candidates: list[dict]) -> list[dict]:
        identities = [
            (chunk_id, row) for row in candidates
            if type(chunk_id := self.physical_chunk_id(row)) is int
        ]
        if not identities:
            return []

        rows = db.execute(
            select(
                DocumentChunk.id, DocumentChunk.document_id, Document.filename,
                DocumentChunk.text, DocumentChunk.page_start, DocumentChunk.page_end,
                DocumentChunk.section,
            ).join(Document, Document.id == DocumentChunk.document_id).where(
                DocumentChunk.id.in_({chunk_id for chunk_id, _ in identities}),
                Document.workspace_id == workspace_id,
                Document.status == "processed", DocumentChunk.retrievable.is_(True),
            )
        ).all()
        canonical = {(row.id, row.document_id): row for row in rows}
        eligible = []
        for chunk_id, result in identities:
            row = canonical.get((chunk_id, result.get("document_id")))
            if row is not None:
                eligible.append({
                    **result, "filename": row.filename, "text": row.text,
                    "page_start": row.page_start, "page_end": row.page_end, "section": row.section,
                })
        if len(eligible) != len(candidates):
            logger.debug(
                "Rejected stale or ineligible retrieval candidates workspace_id=%s count=%s",
                workspace_id, len(candidates) - len(eligible),
            )
        return eligible

    def search(
        self,
        db: Session | None = None,
        workspace_id: int = 0,
        query: str = "",
        limit: int = 5,
        mode: str = "hybrid",
        candidate_pool_size: int | None = None,
    ) -> list[dict]:
        if not query or not query.strip():
            raise EmptySearchQueryError("Search query cannot be empty.")

        if limit <= 0:
            raise ValueError("Search limit must be positive.")

        if mode not in self.VALID_MODES:
            raise ValueError(f"Invalid retrieval mode: {mode}")

        if candidate_pool_size is not None:
            if candidate_pool_size <= 0:
                raise ValueError("Candidate pool size must be positive.")

            if candidate_pool_size < limit:
                raise ValueError(
                    "Candidate pool size must be greater than or equal to limit."
                )

        if db is None:
            from app.db.session import SessionLocal

            with SessionLocal() as session:
                return self.search(
                    db=session,
                    workspace_id=workspace_id,
                    query=query,
                    limit=limit,
                    mode=mode,
                    candidate_pool_size=candidate_pool_size,
                )

        workspace = db.get(Workspace, workspace_id)

        if workspace is None:
            raise WorkspaceNotFoundError("Workspace not found.")

        candidate_limit = (
            candidate_pool_size
            if candidate_pool_size is not None
            else max(self.CANDIDATE_LIMIT, limit * 4)
        )

        dense_limit = limit if mode == "dense" else candidate_limit
        dense_results = self.qdrant_service.search(
            query=query,
            workspace_id=workspace_id,
            limit=dense_limit,
        )
        dense_results = self._eligible(db, workspace_id, dense_results[:dense_limit])

        if mode == "dense":
            selected_results = dense_results[:limit]

        else:
            sparse_results = self.bm25_retriever.search(
                db=db,
                workspace_id=workspace_id,
                query=query,
                limit=candidate_limit,
            )

            fused_results = self.rrf_fusion.fuse(
                dense_results=dense_results,
                sparse_results=self._eligible(db, workspace_id, sparse_results[:candidate_limit]),
                limit=candidate_limit,
            )

            if mode == "hybrid":
                selected_results = fused_results[:limit]

            else:
                selected_results = self.reranker.rerank(
                    query=query,
                    results=fused_results,
                    limit=limit,
                )

        if mode != "dense":
            selected_results = self._eligible(db, workspace_id, selected_results[:limit])
        results = []
        for result in selected_results:
            score = result.get(
                "rerank_score",
                result.get("rrf_score", result.get("score")),
            )

            results.append({
                "document_id": result["document_id"],
                "filename": result["filename"],
                "chunk_id": result["chunk_id"],
                "text": result["text"],
                "page_start": result["page_start"],
                "page_end": result["page_end"],
                "score": score,
            })

        return results
