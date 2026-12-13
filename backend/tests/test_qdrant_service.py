from contextlib import contextmanager
from uuid import uuid4

import pytest
from qdrant_client import models

from app.vector_store.qdrant_service import QdrantService


pytestmark = pytest.mark.live_qdrant


class FakeEmbeddingService:
    """Deterministic embeddings for fast Qdrant integration tests."""

    def embed_text(self, text):
        if "machine learning" in text.lower():
            return [1.0] + [0.0] * 383

        if "cooking" in text.lower():
            return [0.0, 1.0] + [0.0] * 382

        return [0.0, 0.0, 1.0] + [0.0] * 381

    def embed_texts(self, texts):
        return [self.embed_text(text) for text in texts]


@contextmanager
def isolated_collection(service):
    name = f"aura_test_chunks_{uuid4().hex}"
    service.COLLECTION_NAME = name
    try:
        created = service.client.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(
                size=service.VECTOR_SIZE, distance=models.Distance.COSINE
            ),
        )
        if created is not True:
            raise RuntimeError(f"Could not create isolated Qdrant test collection {name}")

        try:
            service.ensure_collection()
            yield service
        finally:
            service.client.delete_collection(name)
    finally:
        service.client.close()


@pytest.fixture
def qdrant_service():
    service = QdrantService(embedding_service=FakeEmbeddingService())
    with isolated_collection(service):
        yield service


def test_collection_creation(qdrant_service):
    assert qdrant_service.client.collection_exists(
        qdrant_service.COLLECTION_NAME
    )


def test_vector_insertion_and_search(qdrant_service):
    from types import SimpleNamespace

    chunks = [
        SimpleNamespace(
            id=101,
            document_id=1,
            chunk_index=0,
            text="Machine learning research methods",
            page_start=1,
            page_end=2,
            token_count=20,
        ),
        SimpleNamespace(
            id=102,
            document_id=2,
            chunk_index=0,
            text="Cooking recipes and ingredients",
            page_start=3,
            page_end=3,
            token_count=15,
        ),
    ]

    inserted = qdrant_service.upsert_chunks(
        chunks,
        workspace_id=1,
    )

    assert inserted == 2

    results = qdrant_service.search(
        query="machine learning",
        workspace_id=1,
        limit=5,
    )

    assert len(results) == 2
    assert results[0]["chunk_id"] == 101
    assert results[0]["workspace_id"] == 1


def test_workspace_filtering(qdrant_service):
    from types import SimpleNamespace

    chunks = [
        SimpleNamespace(
            id=201,
            document_id=10,
            chunk_index=0,
            text="Machine learning research",
            page_start=1,
            page_end=1,
            token_count=10,
        ),
        SimpleNamespace(
            id=202,
            document_id=20,
            chunk_index=0,
            text="Machine learning research",
            page_start=1,
            page_end=1,
            token_count=10,
        ),
    ]

    qdrant_service.upsert_chunks(chunks[:1], workspace_id=1)
    qdrant_service.upsert_chunks(chunks[1:], workspace_id=2)

    results = qdrant_service.search(
        query="machine learning",
        workspace_id=1,
    )

    assert len(results) == 1
    assert results[0]["workspace_id"] == 1


def test_invalid_search_query_is_rejected(qdrant_service):
    with pytest.raises(ValueError):
        qdrant_service.search("", workspace_id=1)


def test_invalid_search_limit_is_rejected(qdrant_service):
    with pytest.raises(ValueError):
        qdrant_service.search(
            "machine learning",
            workspace_id=1,
            limit=0,
        )


def test_stale_cleanup_is_scoped_to_workspace_and_captured_point_ids(qdrant_service):
    from types import SimpleNamespace

    def chunk(chunk_id):
        return SimpleNamespace(
            id=chunk_id, document_id=90, chunk_index=0, text="Machine learning",
            page_start=1, page_end=1, token_count=2,
        )

    qdrant_service.upsert_chunks([chunk(10)], workspace_id=1)
    qdrant_service.upsert_chunks([chunk(20)], workspace_id=2)
    stale = qdrant_service.stale_document_point_ids(90, 1, {30})
    assert len(stale) == 1

    qdrant_service.upsert_chunks([chunk(30)], workspace_id=1)
    qdrant_service.remove_points(stale)
    first = qdrant_service.search("Machine learning", workspace_id=1)
    second = qdrant_service.search("Machine learning", workspace_id=2)
    assert [result["chunk_id"] for result in first] == [30]
    assert [result["chunk_id"] for result in second] == [20]


def test_delete_stale_document_chunks(qdrant_service):
    from types import SimpleNamespace

    document_id = 101

    chunks = [
        SimpleNamespace(
            id=1,
            document_id=document_id,
            chunk_index=0,
            text="Current chunk one",
            page_start=1,
            page_end=1,
            token_count=3,
        ),
        SimpleNamespace(
            id=2,
            document_id=document_id,
            chunk_index=1,
            text="Current chunk two",
            page_start=1,
            page_end=1,
            token_count=3,
        ),
    ]

    qdrant_service.upsert_chunks(chunks, workspace_id=1)

    # Add a vector representing an obsolete chunk.
    stale_chunk = SimpleNamespace(
        id=3,
        document_id=document_id,
        chunk_index=2,
        text="Obsolete chunk",
        page_start=1,
        page_end=1,
        token_count=2,
    )

    qdrant_service.upsert_chunks([stale_chunk], workspace_id=1)

    qdrant_service.delete_stale_document_chunks(
        document_id=document_id,
        valid_chunk_ids=[1, 2],
    )

    results = qdrant_service.search(
        query="Current chunk",
        workspace_id=1,
        limit=10,
    )

    returned_ids = {result["chunk_id"] for result in results}

    assert returned_ids == {1, 2}


