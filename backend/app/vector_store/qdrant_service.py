from uuid import NAMESPACE_URL, uuid5

from qdrant_client.http.exceptions import ApiException

from qdrant_client import QdrantClient, models

from app.core.config import settings
from app.embeddings.embedding_service import EmbeddingService
from app.vector_store.collection import COLLECTION_NAME, PAYLOAD_INDEXES, VECTOR_SIZE


class QdrantService:
    COLLECTION_NAME = COLLECTION_NAME
    VECTOR_SIZE = VECTOR_SIZE

    def __init__(
        self,
        url: str | None = None,
        embedding_service: EmbeddingService | None = None,
        *,
        client: QdrantClient | None = None,
    ):
        self.client = (
            client if client is not None
            else QdrantClient(url=settings.qdrant_url if url is None else url)
        )
        self.embedding_service = (
            embedding_service or EmbeddingService()
        )

    def ensure_collection(self) -> None:
        if settings.managed_startup:
            return
        if not self.client.collection_exists(self.COLLECTION_NAME):
            self.client.create_collection(
                collection_name=self.COLLECTION_NAME,
                vectors_config=models.VectorParams(
                    size=self.VECTOR_SIZE,
                    distance=models.Distance.COSINE,
                ),
            )

        # Index fields used for filtered retrieval and cleanup.
        for field, schema in PAYLOAD_INDEXES.items():
            self.client.create_payload_index(
                collection_name=self.COLLECTION_NAME, field_name=field, field_schema=schema,
            )

    def upsert_chunks(
        self,
        chunks: list,
        workspace_id: int,
        *,
        verify_owner=None,
    ) -> int:
        if not chunks:
            return 0

        texts = [chunk.text for chunk in chunks]

        vectors = self.embedding_service.embed_texts(texts)

        points = []

        for chunk, vector in zip(chunks, vectors):
            point_id = str(
                uuid5(
                    NAMESPACE_URL,
                    f"aura:document:{chunk.document_id}:chunk:{chunk.id}",
                )
            )

            points.append(
                models.PointStruct(
                    id=point_id,
                    vector=vector,
                    payload={
                        "chunk_id": chunk.id,
                        "document_id": chunk.document_id,
                        "workspace_id": workspace_id,
                        "chunk_index": chunk.chunk_index,
                        "text": chunk.text,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                        "token_count": chunk.token_count,
                        "section": getattr(chunk, "section", "body"),
                        "retrievable": getattr(chunk, "retrievable", True),
                    },
                )
            )

        self.ensure_collection()
        if verify_owner is not None:
            verify_owner()

        result = self.client.upsert(
            collection_name=self.COLLECTION_NAME,
            points=points,
            wait=True,
        )
        if result.status != models.UpdateStatus.COMPLETED:
            raise ApiException("Vector upsert did not complete.")

        return len(points)

    def search(
        self,
        query: str,
        workspace_id: int,
        limit: int = 5,
    ) -> list[dict]:
        if not query or not query.strip():
            raise ValueError("Search query cannot be empty.")

        if limit <= 0:
            raise ValueError("Search limit must be positive.")

        self.ensure_collection()

        query_vector = self.embedding_service.embed_text(query)

        results = self.client.query_points(
            collection_name=self.COLLECTION_NAME,
            query=query_vector,
            query_filter=models.Filter(
                must=[
                    models.FieldCondition(
                        key="workspace_id",
                        match=models.MatchValue(value=workspace_id),
                    ),
                    models.FieldCondition(
                        key="retrievable",
                        match=models.MatchValue(value=True),
                    ),
                ]
            ),
            limit=limit,
            with_payload=True,
        )

        return [
            {
                "score": point.score,
                **point.payload,
            }
            for point in results.points
        ]

    def delete_document_chunks(self, document_id: int) -> None:
        if not self.client.collection_exists(self.COLLECTION_NAME):
            return

        self.client.delete(
            collection_name=self.COLLECTION_NAME,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="document_id",
                            match=models.MatchValue(value=document_id),
                        )
                    ]
                )
            ),
            wait=True,
        )

    def delete_stale_document_chunks(
        self,
        document_id: int,
        valid_chunk_ids: list[int],
    ) -> None:
        if not self.client.collection_exists(self.COLLECTION_NAME):
            return

        valid_ids = set(valid_chunk_ids)
        offset = None

        while True:
            points, next_offset = self.client.scroll(
                collection_name=self.COLLECTION_NAME,
                scroll_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="document_id",
                            match=models.MatchValue(value=document_id),
                        )
                    ]
                ),
                limit=500,
                offset=offset,
                with_payload=["chunk_id"],
                with_vectors=False,
            )

            stale_point_ids = [
                point.id
                for point in points
                if point.payload.get("chunk_id") not in valid_ids
            ]

            if stale_point_ids:
                self.client.delete(
                    collection_name=self.COLLECTION_NAME,
                    points_selector=models.PointIdsList(
                        points=stale_point_ids,
                    ),
                    wait=True,
                )

            if next_offset is None:
                break

            offset = next_offset

    def stale_document_point_ids(
        self, document_id: int, workspace_id: int, valid_chunk_ids: set[int],
    ) -> list:
        if not self.client.collection_exists(self.COLLECTION_NAME):
            return []

        scope = self._document_filter(document_id, workspace_id)
        stale = []
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name=self.COLLECTION_NAME,
                scroll_filter=scope, limit=500, offset=offset,
                with_payload=["chunk_id"], with_vectors=False,
            )
            stale.extend(point.id for point in points if (point.payload or {}).get("chunk_id") not in valid_chunk_ids)
            if offset is None:
                return stale

    @staticmethod
    def _document_filter(document_id: int, workspace_id: int) -> models.Filter:
        return models.Filter(must=[
            models.FieldCondition(key="workspace_id", match=models.MatchValue(value=workspace_id)),
            models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id)),
        ])

    def confirm_document_absent(self, document_id: int, workspace_id: int) -> None:
        if not self.client.collection_exists(self.COLLECTION_NAME):
            return
        result = self.client.count(
            collection_name=self.COLLECTION_NAME,
            count_filter=self._document_filter(document_id, workspace_id), exact=True,
        )
        if result.count:
            raise ApiException("Document points remain after removal.")

    def remove_points(self, point_ids: list) -> None:
        if point_ids:
            result = self.client.delete(
                collection_name=self.COLLECTION_NAME,
                points_selector=models.PointIdsList(points=point_ids), wait=True,
            )
            if result.status != models.UpdateStatus.COMPLETED:
                raise ApiException("Vector removal did not complete.")
