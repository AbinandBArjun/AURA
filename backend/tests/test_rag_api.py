import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy.orm import Session

from app.api.routes import conversations as conversation_route
from app.api.routes import rag as rag_route
from app.models import Workspace
from app.services.conversation_service import ConversationService
from app.services.rag_service import RAGService
from app.services.search_service import SearchService


def test_rag_answer_uses_server_resolved_workspace(
    client,
    current_workspace,
    monkeypatch,
):
    captured = {}

    class FakeRAGService:
        def __init__(self, search_service):
            captured["search_service"] = search_service

        def answer(self, workspace_id, question, limit):
            captured["workspace_id"] = workspace_id
            captured["question"] = question
            captured["limit"] = limit

            return {
                "question": question,
                "answer": "Retrieval-augmented generation combines retrieval and generation. [S1]",
                "citations": [],
                "evidence_count": 1,
                "claims": [],
            }

    monkeypatch.setattr(
        rag_route,
        "SearchService",
        lambda: "fake-search-service",
    )
    monkeypatch.setattr(
        rag_route,
        "RAGService",
        FakeRAGService,
    )

    response = client.post(
        "/api/v1/rag/answer",
        json={
            "question": "What is retrieval-augmented generation?",
            "limit": 7,
        },
    )

    assert response.status_code == 200
    assert response.json()["question"] == (
        "What is retrieval-augmented generation?"
    )
    assert response.json()["evidence_count"] == 1

    assert captured["workspace_id"] == current_workspace.id
    assert captured["question"] == (
        "What is retrieval-augmented generation?"
    )
    assert captured["limit"] == 7
    assert captured["search_service"] == "fake-search-service"


def test_rag_answer_rejects_client_supplied_workspace_id(
    client,
    current_workspace,
):
    response = client.post(
        "/api/v1/rag/answer",
        json={
            "workspace_id": current_workspace.id,
            "question": "What is retrieval-augmented generation?",
            "limit": 5,
        },
    )

    assert response.status_code == 422


def test_rag_answer_returns_404_for_missing_workspace(
    client,
    current_workspace,
    monkeypatch,
    test_engine,
):
    # Simulate the workspace disappearing after the dependency resolves it.
    with Session(test_engine) as db:
        db.delete(db.get(Workspace, current_workspace.id))
        db.commit()
    monkeypatch.setattr("app.db.session.SessionLocal", lambda: Session(test_engine))
    monkeypatch.setattr(rag_route, "SearchService", lambda: SearchService(
        qdrant_service=object(), bm25_retriever=object(), reranker=object(),
    ))

    response = client.post(
        "/api/v1/rag/answer",
        json={"question": "Find evidence about RAG."},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Workspace not found."


def test_rag_answer_returns_503_for_rag_error(
    client,
    current_workspace,
    monkeypatch,
):
    class FakeRAGService:
        def __init__(self, search_service):
            pass

        def answer(self, workspace_id, question, limit):
            raise rag_route.RAGError()

    monkeypatch.setattr(
        rag_route,
        "SearchService",
        lambda: "fake-search-service",
    )
    monkeypatch.setattr(
        rag_route,
        "RAGService",
        FakeRAGService,
    )

    response = client.post(
        "/api/v1/rag/answer",
        json={"question": "Find evidence about RAG."},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Answer generation failed."
    )


class FixtureSearch:
    def search(self, **kwargs):
        return [{
            "document_id": 1, "filename": "fixture.pdf", "chunk_id": 7,
            "page_start": 1, "page_end": 1, "score": 0.9,
            "text": "Synthetic passage says the badge is violet.",
        }]


@pytest.mark.parametrize("fail_verification", [False, True], ids=["answer", "verifier"])
def test_rag_maps_upstream_failures_to_sanitized_503(
    client, current_workspace, monkeypatch, caplog, fail_verification,
):
    monkeypatch.setattr(rag_route, "SearchService", FixtureSearch)
    request = httpx.Request("POST", "http://localhost/api/generate")
    if fail_verification:
        outputs = [
            httpx.Response(200, json={"response": "The badge is violet [S1]."}, request=request),
            httpx.Response(200, json={"response": "synthetic invalid verdict"}, request=request),
        ]
        expected = "Semantic claim verification failed."
        diagnostic = "stage=semantic_verification category=verification_failure"
    else:
        outputs = [httpx.ConnectError("synthetic confidential connection detail", request=request)]
        expected = "Answer generation failed."
        diagnostic = "stage=answer category=connection"

    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = outputs
        response = client.post("/api/v1/rag/answer", json={"question": "What is the badge color?"})

    assert response.status_code == 503
    assert response.json() == {"detail": expected}
    assert diagnostic in caplog.text
    assert "synthetic confidential connection detail" not in caplog.text
    assert "synthetic invalid verdict" not in caplog.text
    assert "Synthetic passage" not in caplog.text


@pytest.fixture(params=["rag", "conversation"])
def generation_endpoint(request, client, current_workspace, monkeypatch):
    question = "What is the badge color?"
    if request.param == "rag":
        monkeypatch.setattr(rag_route, "SearchService", FixtureSearch)
        return "/api/v1/rag/answer", {"question": question}, None

    monkeypatch.setattr(conversation_route, "ConversationService", lambda db, workspace_id:
        ConversationService(db, workspace_id, rag_service=RAGService(search_service=FixtureSearch()))
    )
    created = client.post("/api/v1/conversations", json={})
    assert created.status_code == 201
    history = f"/api/v1/conversations/{created.json()['id']}"
    return f"{history}/messages", {"content": question}, history


@pytest.mark.parametrize("fault", [ValueError, RuntimeError])
def test_generation_internal_errors_return_sanitized_http_500(client, generation_endpoint, caplog, fault):
    path, payload, history = generation_endpoint
    marker = "synthetic-sensitive-internal-detail"
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = fault(marker)
        response = client.post(path, json=payload)

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert marker not in response.text
    assert f"stage=answer category=internal_error exception={fault.__name__}" in caplog.text
    assert marker not in caplog.text
    assert "Synthetic passage" not in caplog.text
    if history:
        assert client.get(history).json()["messages"] == []


@pytest.mark.parametrize("blank", ["", "  "])
def test_generation_preserves_blank_question_validation(client, generation_endpoint, blank):
    path, payload, _ = generation_endpoint
    response = client.post(path, json=dict.fromkeys(payload, blank))
    if blank:
        assert response.status_code == 404
        assert response.json() == {"detail": "Question cannot be empty."}
    else:
        assert response.status_code == 422


@pytest.mark.parametrize("failure", ["transport", "malformed"])
def test_generation_sanitizes_known_failure_and_explicit_retry_succeeds(
    client, generation_endpoint, caplog, failure,
):
    path, payload, history = generation_endpoint
    marker = "synthetic-sensitive-upstream-detail"
    request = httpx.Request("POST", "http://localhost/api/generate")
    upstream = (
        httpx.ConnectError(marker, request=request)
        if failure == "transport"
        else httpx.Response(200, json={"response": {"text": marker}}, request=request)
    )
    answer = "The badge is violet [S1]."
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = [
            upstream,
            httpx.Response(200, json={"response": answer}, request=request),
            httpx.Response(200, json={
                "response": '{"status":"supported","rationale":"Direct support.","evidence_ids":["S1"]}',
            }, request=request),
        ]
        failed = client.post(path, json=payload)
        assert failed.status_code == 503
        assert failed.json() == {"detail": "Answer generation failed."}
        assert marker not in failed.text
        assert marker not in caplog.text
        category = "connection" if failure == "transport" else "invalid_structure"
        assert f"stage=answer category={category}" in caplog.text
        if history:
            rejected = client.get(history).json()
            assert rejected["messages"] == []
            assert rejected["title"] == "New conversation"
        retried = client.post(path, json=payload)

    turn = retried.json()
    if history:
        assert retried.status_code == 201
        saved = client.get(history).json()
        assert saved["title"] == payload["content"]
        expected_assistant = {
            **turn["assistant_message"],
            "citations": [
                {**citation, "source_available": False}
                for citation in turn["assistant_message"]["citations"]
            ],
        }
        assert saved["messages"] == [turn["user_message"], expected_assistant]
        assert [(message["role"], message["content"]) for message in saved["messages"]] == [
            ("user", payload["content"]), ("assistant", answer),
        ]
        citations = turn["assistant_message"]["citations"]
    else:
        assert retried.status_code == 200
        assert turn["question"] == payload["question"]
        assert turn["answer"] == answer
        citations = turn["citations"]
    assert turn["evidence_count"] == 1
    assert [(c["source_id"], c["document_id"], c["chunk_id"]) for c in citations] == [
        ("S1", 1, 7),
    ]


def test_send_to_missing_conversation_returns_404(client, current_workspace, monkeypatch):
    monkeypatch.setattr(conversation_route, "ConversationService", lambda db, workspace_id:
        ConversationService(db, workspace_id, rag_service=RAGService(search_service=FixtureSearch()))
    )
    response = client.post("/api/v1/conversations/999/messages", json={"content": "Where is it?"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation not found."}


def test_overlapping_rag_failures_keep_independent_attempt_ids(
    client, current_workspace, monkeypatch, caplog,
):
    monkeypatch.setattr(rag_route, "SearchService", FixtureSearch)
    overlap = Barrier(2, timeout=5)

    def fail(*args, **kwargs):
        overlap.wait()
        raise ValueError("synthetic-overlapping-internal-detail")

    def submit(question):
        return client.post("/api/v1/rag/answer", json={"question": question})

    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = fail
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(submit, "Question one")
            second = pool.submit(submit, "Question two")
            responses = [first.result(timeout=10), second.result(timeout=10)]

    assert [response.status_code for response in responses] == [500, 500]
    attempts = re.findall(
        r"attempt_id=([0-9a-f]{32}) stage=answer category=internal_error exception=ValueError",
        caplog.text,
    )
    assert len(attempts) == len(set(attempts)) == 2
    assert "synthetic-overlapping-internal-detail" not in caplog.text
