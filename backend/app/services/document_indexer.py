from qdrant_client.http.exceptions import ApiException
from app.vector_store.qdrant_service import QdrantService


class DocumentIndexingError(Exception):
    """Raised when document chunks cannot be indexed."""


class DocumentIndexer:

    def __init__(self, qdrant_service=None):
        self.qdrant_service = qdrant_service or QdrantService()

    def index_document(
        self,
        chunks: list,
        document_id: int,
        workspace_id: int,
        verify_owner,
    ) -> int:
        retrievable_chunks = [
            chunk for chunk in chunks if chunk.retrievable
        ]

        try:
            stale = self.qdrant_service.stale_document_point_ids(
                document_id, workspace_id, {chunk.id for chunk in retrievable_chunks},
            )
            indexed_count = 0

            # Skip upsert when no chunks are eligible.
            if retrievable_chunks:
                indexed_count = self.qdrant_service.upsert_chunks(
                    chunks=retrievable_chunks,
                    workspace_id=workspace_id,
                    verify_owner=verify_owner,
                )

            # Validate the indexing result.
            if indexed_count != len(retrievable_chunks):
                raise DocumentIndexingError(
                    f"Expected {len(retrievable_chunks)} retrievable "
                    f"vectors, but indexed {indexed_count}."
                )

            # Never rediscover points after ownership may have moved on.
            verify_owner()
            self.qdrant_service.remove_points(stale)

            return indexed_count

        except ApiException as exc:
            raise DocumentIndexingError("Vector store request failed.") from exc
