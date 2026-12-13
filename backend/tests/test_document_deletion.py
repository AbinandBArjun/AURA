from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.api.routes import documents as routes
from app.models import Document, DocumentChunk, DocumentPage, Workspace
from app.services import document_storage


@pytest.fixture
def deletion_store(monkeypatch, tmp_path):
    monkeypatch.setattr(document_storage, "UPLOAD_DIR", tmp_path)
    store = Mock()
    store.stale_document_point_ids.return_value = [11]
    monkeypatch.setattr(routes, "QdrantService", lambda: store)
    return store


def upload(client):
    response = client.post(
        "/api/v1/documents/upload",
        files={"file": ("fixture.pdf", b"%PDF-synthetic deletion fixture", "application/pdf")},
    )
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.parametrize("state", ["uploaded", "processed", "failed", "index_failed", "needs_ocr", "indexing"])
def test_deletion_cascades_and_returns_empty_204(client, current_workspace, db_session, tmp_path, deletion_store, state):
    doc_id = upload(client)
    document = db_session.get(Document, doc_id)
    path = tmp_path / document.storage_key
    document.status = state
    db_session.add_all([
        DocumentPage(document_id=doc_id, page_number=1, text="fixture", char_count=7),
        DocumentChunk(document_id=doc_id, chunk_index=0, text="fixture", token_count=1, page_start=1, page_end=1),
    ])
    db_session.commit()

    response = client.delete(f"/api/v1/documents/{doc_id}")
    assert response.status_code == 204 and response.content == b""
    deletion_store.stale_document_point_ids.assert_called_once_with(doc_id, current_workspace.id, set())
    deletion_store.remove_points.assert_called_once_with([11])
    deletion_store.confirm_document_absent.assert_called_once_with(doc_id, current_workspace.id)
    db_session.expire_all()
    assert not path.exists()
    assert db_session.get(Document, doc_id) is None
    assert not db_session.scalars(select(DocumentChunk)).all()
    assert not db_session.scalars(select(DocumentPage)).all()
    assert db_session.get(Workspace, current_workspace.id).corpus_revision == 1
    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 404


def test_failed_cleanup_can_resume_and_processing_cannot_republish(
    client, current_workspace, db_session, deletion_store,
):
    from qdrant_client.http.exceptions import ApiException

    doc_id = upload(client)
    deletion_store.confirm_document_absent.side_effect = [ApiException("private detail"), None]
    response = client.delete(f"/api/v1/documents/{doc_id}")
    assert response.status_code == 503 and "private detail" not in response.text
    assert client.get("/api/v1/documents").json()[0]["status"] == "deleting"
    assert client.post(f"/api/v1/documents/{doc_id}/process").status_code == 409
    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 204
    db_session.expire_all()
    assert db_session.get(Workspace, current_workspace.id).corpus_revision == 1


def test_unsafe_path_is_rejected_before_vector_cleanup(client, current_workspace, db_session, deletion_store):
    doc_id = upload(client)
    db_session.get(Document, doc_id).storage_key = "../outside.pdf"
    db_session.commit()
    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 409
    deletion_store.stale_document_point_ids.assert_not_called()


def test_valid_missing_file_and_foreign_ids(client, current_workspace, db_session, tmp_path, deletion_store):
    from app.models import User

    doc_id = upload(client)
    doc = db_session.get(Document, doc_id)
    (tmp_path / doc.storage_key).unlink()
    other = Workspace(name="other", owner=User(email="delete-other@example.test"))
    foreign = Document(
        workspace=other, filename="foreign.pdf", storage_key=doc.storage_key,
        size_bytes=1, checksum_sha256="foreign", content_type="application/pdf",
    )
    db_session.add(foreign)
    db_session.commit()
    missing = client.delete("/api/v1/documents/9999")
    forbidden = client.delete(f"/api/v1/documents/{foreign.id}")
    assert (forbidden.status_code, forbidden.json()) == (missing.status_code, missing.json())
    assert client.delete(f"/api/v1/documents/{doc_id}").status_code == 204
