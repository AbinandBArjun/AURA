import pytest
from sqlalchemy import event, select

from app.models import Conversation, ConversationMessage, Document, DocumentChunk, User, Workspace
from app.services import conversation_service


def test_history_reports_exact_scoped_current_sources_without_rewriting_snapshots(
    client, current_workspace, db_session, test_engine,
):
    foreign = Workspace(name="foreign", owner=User(email="history-other@example.test"))

    def source(workspace, key):
        return DocumentChunk(
            document=Document(
                workspace=workspace, filename=key + ".pdf", storage_key=key + ".pdf",
                content_type="application/pdf", checksum_sha256=key, status="processed", size_bytes=1,
            ),
            chunk_index=0, token_count=1, page_start=1, page_end=1, text="text", retrievable=True,
        )

    owner = db_session.get(Workspace, current_workspace.id)
    original, unrelated, other = source(owner, "orig"), source(owner, "unrelated"), source(foreign, "foreign")
    db_session.add_all([original, unrelated, other])
    db_session.flush()

    def citation(label, document_id, chunk_id):
        return {
            "source_id": label, "document_id": document_id, "chunk_id": chunk_id,
            "filename": "saved filename.pdf", "page_start": 2, "page_end": 3, "score": 0.4,
        }

    snapshot = [
        citation("S1", original.document_id, original.id),
        citation("S2", original.document_id, unrelated.id),
        citation("S3", other.document_id, other.id),
    ]
    message = ConversationMessage(
        conversation=Conversation(workspace_id=owner.id, title="Fixture"),
        content="Historical answer", role="assistant", citations=snapshot,
    )
    db_session.add(message)
    db_session.commit()
    url = f"/api/v1/conversations/{message.conversation_id}"
    source_queries = []

    def count_queries(conn, cursor, statement, parameters, context, executemany):
        if "JOIN documents" in statement and "document_chunks.retrievable" in statement:
            source_queries.append(statement)

    def history():
        response = client.get(url)
        assert response.status_code == 200
        message_result = response.json()["messages"][0]
        assert message_result["content"] == "Historical answer"
        contents = message_result["citations"]
        assert [{k: v for k, v in item.items() if k != "source_available"} for item in contents] == snapshot
        return [item["source_available"] for item in contents]

    event.listen(test_engine, "before_cursor_execute", count_queries)
    try:
        assert history() == [True, False, False]
        assert len(source_queries) == 1
        original.document.status = "indexing"
        db_session.commit()
        assert history() == [False, False, False]
        original.document.status = "processed"
        original.retrievable = False
        db_session.commit()
        assert history() == [False, False, False]
        original.document.status = "deleting"
        original.retrievable = True
        db_session.commit()
        assert history() == [False, False, False]
        db_session.delete(original.document)
        db_session.commit()
        assert history() == [False, False, False]
    finally:
        event.remove(test_engine, "before_cursor_execute", count_queries)
    assert db_session.scalar(select(ConversationMessage)).citations == snapshot


@pytest.mark.parametrize("operation", ["history", "list", "create", "missing", "foreign"])
def test_sql_only_conversation_routes_do_not_construct_rag(
    client, current_workspace, db_session, monkeypatch, operation,
):
    calls = []

    def forbid_rag_construction():
        calls.append("RAGService")
        raise AssertionError("A SQL-only conversation operation constructed RAGService")

    monkeypatch.setattr(conversation_service, "RAGService", forbid_rag_construction)
    own = Conversation(workspace_id=current_workspace.id, title="Own conversation")
    foreign = Conversation(
        workspace=Workspace(name="Foreign", owner=User(email="sql-only@example.test")),
        title="Foreign conversation",
    )
    db_session.add_all([own, foreign])
    db_session.commit()
    url = "/api/v1/conversations"

    if operation == "history":
        response = client.get(f"{url}/{own.id}")
        assert response.status_code == 200
        assert response.json()["id"] == own.id
        assert response.json()["messages"] == []
    elif operation == "list":
        response = client.get(url)
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [own.id]
    elif operation == "create":
        response = client.post(url, json={"title": "Created offline"})
        assert response.status_code == 201
        assert response.json()["workspace_id"] == current_workspace.id
        assert db_session.get(Conversation, response.json()["id"]).title == "Created offline"
    else:
        conversation_id = foreign.id if operation == "foreign" else foreign.id + 1
        response = client.get(f"{url}/{conversation_id}")
        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found."}

    assert not calls
