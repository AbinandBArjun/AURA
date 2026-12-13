from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.models import Document, DocumentChunk, Workspace
from app.services.search_service import SearchService
from evaluation.portable_benchmark.ranking import LogicalMapping, search_service


def add_source(db, workspace, key, physical_id, *, status="processed", retrievable=True):
    document = Document(
        workspace=workspace, filename=f"{key}.pdf", content_type="application/pdf",
        size_bytes=10, checksum_sha256=key, storage_key=f"{key}.pdf", status=status,
    )
    chunk = DocumentChunk(
        id=physical_id, document=document, chunk_index=0, text="Shared evidence.",
        page_start=1, page_end=1, token_count=2, section="body", retrievable=retrievable,
    )
    db.add(chunk)
    db.flush()
    return chunk


def portable_service(workspace_id, entries):
    documents, catalog = [], []
    for index, (document_id, chunk_id, logical_id) in enumerate(entries):
        key = f"doc-{index}"
        documents.append(SimpleNamespace(
            document_key=key, document_id=document_id, passages=[
                SimpleNamespace(chunk_id=chunk_id, passage_id=logical_id, vector_id=key),
            ],
        ))
        catalog.append(SimpleNamespace(key=key, passages=[
            SimpleNamespace(passage_id=logical_id, chunk=SimpleNamespace(
                text="Shared evidence.", page_start=1, page_end=1, section="body",
                retrievable=True, token_count=2, chunk_index=0,
            )),
        ]))
    mapping = LogicalMapping(SimpleNamespace(workspace_id=workspace_id, documents=documents), catalog)
    client, embedding, reranker = Mock(), Mock(), Mock()
    client.query_points.return_value.points = [
        SimpleNamespace(id=point_id, payload=payload, score=1.0)
        for point_id, payload in mapping.points.items()
    ]
    embedding.embed_text.return_value = [1.0] + [0.0] * 383
    reranker.rerank.side_effect = lambda query, results, limit: [
        {**row, "rerank_score": 1.0} for row in reversed(results)
    ]
    return search_service(client, embedding, reranker, mapping), reranker


@pytest.mark.parametrize("mode", ["dense", "hybrid", "hybrid_rerank"])
def test_portable_gate_uses_physical_identity_and_preserves_logical_order(db_session, test_workspace, mode):
    z = add_source(db_session, test_workspace, "z", 100)
    a = add_source(db_session, test_workspace, "a", 200)
    service, reranker = portable_service(test_workspace.id, [
        (z.document_id, z.id, "passage/z"), (a.document_id, a.id, "passage/a"),
    ])
    results = service.search(db_session, test_workspace.id, "shared evidence", mode=mode)
    assert [row["chunk_id"] for row in results] == ["passage/a", "passage/z"]
    assert [row["filename"] for row in results] == ["a.pdf", "z.pdf"]
    assert all("physical_chunk_id" not in row for row in results)
    if mode == "hybrid":
        assert results[0]["score"] == pytest.approx(2 / 61)
    if mode == "hybrid_rerank":
        fused = reranker.rerank.call_args.args[1]
        assert [row["physical_chunk_id"] for row in fused] == [200, 100]
        assert [(row["dense_rank"], row["sparse_rank"]) for row in fused] == [(1, 1), (2, 2)]


@pytest.mark.parametrize("defect", ["missing", "stale", "excluded", "indexing", "foreign", "association"])
def test_portable_gate_rejects_bad_physical_identity(db_session, test_workspace, defect):
    current = add_source(db_session, test_workspace, "valid", 10)
    target_document, target_chunk, logical = current.document_id, 900, current.id
    if defect == "stale":
        stale = DocumentChunk(
            id=900, document=current.document, chunk_index=1, text="Shared evidence.",
            page_start=1, page_end=1, token_count=2, section="body", retrievable=True,
        )
        db_session.add(stale)
        db_session.flush()
        db_session.delete(stale)
        db_session.flush()
    elif defect == "excluded":
        target_chunk = current.id
        current.retrievable = False
        db_session.flush()
    elif defect == "indexing":
        target_chunk = current.id
        current.document.status = "indexing"
        db_session.flush()
    elif defect == "foreign":
        other = Workspace(name="outside", owner_id=test_workspace.owner_id)
        foreign = add_source(db_session, other, "foreign", 900)
        target_document = foreign.document_id
    elif defect == "association":
        different = add_source(db_session, test_workspace, "different", 900)
        target_chunk = different.id

    service, _ = portable_service(test_workspace.id, [(target_document, target_chunk, logical)])
    assert service.search(db_session, test_workspace.id, "shared evidence", mode="dense") == []


def test_normal_search_uses_physical_chunk_id_and_sql_text(db_session, test_workspace):
    chunk = add_source(db_session, test_workspace, "source", 100)
    dense = Mock()
    dense.search.return_value = [
        {"document_id": chunk.document_id, "chunk_id": chunk.id, "physical_chunk_id": 999,
         "text": "Derived payload", "score": 1.0},
    ]
    results = SearchService(qdrant_service=dense).search(
        db_session, test_workspace.id, "shared evidence", mode="dense",
    )
    assert results[0]["chunk_id"] == chunk.id
    assert results[0]["text"] == chunk.text
