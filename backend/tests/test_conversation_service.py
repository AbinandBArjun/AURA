import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import Conversation, ConversationMessage, User, Workspace
from app.services import conversation_service
from app.services.conversation_service import (
    ConversationNotFoundError,
    ConversationService,
)
from app.services.rag_service import RAGError, RAGService


class FakeRAGService:
    def __init__(self, answer="Evidence-grounded answer.", evidence_count=2):
        self.answer_text = answer
        self.evidence_count = evidence_count
        self.questions = []
        self.workspace_ids = []

    def answer(self, workspace_id, question, limit):
        self.workspace_ids.append(workspace_id)
        self.questions.append((question, limit))

        return {
            "question": question,
            "answer": self.answer_text,
            "citations": [],
            "evidence_count": self.evidence_count,
            "claims": [],
        }


class FakeOllamaClient:
    def __init__(self, response="Resolved standalone question."):
        self.response = response
        self.prompts = []
        self.calls = 0

    def generate(self, prompt, system_prompt, temperature):
        self.calls += 1
        self.prompts.append(prompt)
        return self.response


def test_create_and_list_conversations(db_session, test_workspace):
    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=FakeRAGService(),
        ollama_client=FakeOllamaClient(),
    )

    first = service.create_conversation("First discussion")
    second = service.create_conversation("Second discussion")

    conversations = service.list_conversations()

    assert first.id is not None
    assert second.id is not None
    assert len(conversations) == 2
    assert {item.title for item in conversations} == {
        "First discussion",
        "Second discussion",
    }
    assert all(
        item.workspace_id == test_workspace.id
        for item in conversations
    )


def test_get_conversation_returns_persisted_messages(
    db_session,
    test_workspace,
):
    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=FakeRAGService(),
        ollama_client=FakeOllamaClient(),
    )

    conversation = service.create_conversation("History test")

    db_session.add_all([
        ConversationMessage(
            conversation_id=conversation.id,
            role="user",
            content="What is RAG?",
            citations=[],
        ),
        ConversationMessage(
            conversation_id=conversation.id,
            role="assistant",
            content="RAG combines retrieval and generation.",
            citations=[],
        ),
    ])
    db_session.commit()

    result = service.get_conversation(conversation.id)

    assert len(result.messages) == 2
    assert result.messages[0].role == "user"
    assert result.messages[1].role == "assistant"


def test_first_message_persists_user_and_assistant_turn(
    db_session,
    test_workspace,
    monkeypatch,
):
    def forbid_default_rag():
        pytest.fail("Default RAGService replaced the injected service")

    monkeypatch.setattr(conversation_service, "RAGService", forbid_default_rag)
    rag = FakeRAGService(
        answer="RAG combines retrieval and generation.",
        evidence_count=3,
    )
    ollama = FakeOllamaClient()

    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=rag,
        ollama_client=ollama,
    )

    conversation = service.create_conversation()

    result = service.send_message(
        conversation_id=conversation.id,
        content="What is retrieval-augmented generation?",
        limit=7,
    )

    messages = service.get_conversation(conversation.id).messages

    assert len(messages) == 2
    assert messages[0].role == "user"
    assert messages[0].content == (
        "What is retrieval-augmented generation?"
    )
    assert messages[1].role == "assistant"
    assert messages[1].content == (
        "RAG combines retrieval and generation."
    )

    assert conversation.title == (
        "What is retrieval-augmented generation?"
    )
    assert result["evidence_count"] == 3

    assert rag.questions == [
        ("What is retrieval-augmented generation?", 7)
    ]
    assert rag.workspace_ids == [test_workspace.id]

    # No history exists on the first turn, so question rewriting is skipped.
    assert ollama.calls == 0


def test_default_rag_is_constructed_once_on_first_message(
    db_session, test_workspace,
):
    rag = FakeRAGService()
    with patch.object(conversation_service, "RAGService", return_value=rag) as factory:
        service = ConversationService(
            db=db_session, workspace_id=test_workspace.id, ollama_client=FakeOllamaClient(),
        )
        conversation = service.create_conversation()
        with pytest.raises(ConversationNotFoundError):
            service.send_message(conversation.id + 1, "Missing conversation")
        factory.assert_not_called()

        service.send_message(conversation.id, "First question")
        service.send_message(conversation.id, "Follow-up question")
        factory.assert_called_once_with()

    messages = service.get_conversation(conversation.id).messages
    assert [message.role for message in messages] == ["user", "assistant", "user", "assistant"]
    assert len(rag.questions) == 2


def test_rag_constructor_failure_does_not_persist_turn(
    client, current_workspace, monkeypatch,
):
    def fail_construction():
        raise OSError("private model cache path")

    monkeypatch.setattr(conversation_service, "RAGService", fail_construction)
    url = "/api/v1/conversations"
    created = client.post(url, json={})
    assert created.status_code == 201
    conversation = created.json()
    detail_url = f"{url}/{conversation['id']}"

    failed = client.post(f"{detail_url}/messages", json={"content": "First question"})
    assert failed.status_code == 500
    assert "private model cache path" not in failed.text
    history = client.get(detail_url)
    assert history.status_code == 200
    assert history.json()["title"] == conversation["title"] == "New conversation"
    assert history.json()["updated_at"] == conversation["updated_at"]
    assert history.json()["messages"] == []

    monkeypatch.setattr(conversation_service, "RAGService", FakeRAGService)
    retried = client.post(f"{detail_url}/messages", json={"content": "First question"})
    assert retried.status_code == 201
    assert "source_available" not in retried.text
    history = client.get(detail_url).json()
    assert history["title"] == "First question"
    assert [entry["role"] for entry in history["messages"]] == ["user", "assistant"]


def test_follow_up_question_uses_conversation_history(
    db_session,
    test_workspace,
):
    rag = FakeRAGService()
    ollama = FakeOllamaClient(
        response="Explain the advantages of retrieval-augmented generation."
    )

    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=rag,
        ollama_client=ollama,
    )

    conversation = service.create_conversation()

    service.send_message(
        conversation_id=conversation.id,
        content="What is retrieval-augmented generation?",
    )

    service.send_message(
        conversation_id=conversation.id,
        content="What are its advantages?",
    )

    messages = service.get_conversation(conversation.id).messages

    assert ollama.calls == 1
    assert "What is retrieval-augmented generation?" in ollama.prompts[0]
    assert "What are its advantages?" in ollama.prompts[0]

    # The second RAG request receives the context-resolved question.
    assert rag.questions[1][0] == (
        "Explain the advantages of retrieval-augmented generation."
    )

    # The original user wording remains unchanged in persisted history.
    assert messages[2].content == "What are its advantages?"
    assert messages[2].role == "user"


def test_conversation_isolation_between_workspaces(
    db_session,
    test_workspace,
):
    conversation = Conversation(
        workspace_id=test_workspace.id,
        title="Private discussion",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)

    other_workspace_id = test_workspace.id + 10000

    service = ConversationService(
        db=db_session,
        workspace_id=other_workspace_id,
        rag_service=FakeRAGService(),
        ollama_client=FakeOllamaClient(),
    )

    with pytest.raises(ConversationNotFoundError):
        service.get_conversation(conversation.id)

    with pytest.raises(ConversationNotFoundError):
        service.send_message(
            conversation_id=conversation.id,
            content="Try to access this conversation.",
        )


def test_rag_failure_does_not_persist_partial_turn(
    db_session,
    test_workspace,
):
    class FailingRAGService:
        def answer(self, workspace_id, question, limit):
            raise RuntimeError("Simulated RAG failure.")

    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=FailingRAGService(),
        ollama_client=FakeOllamaClient(),
    )

    conversation = service.create_conversation()

    with pytest.raises(RuntimeError, match="Simulated RAG failure"):
        service.send_message(
            conversation_id=conversation.id,
            content="A question that cannot be answered.",
        )

    refreshed = service.get_conversation(conversation.id)

    assert refreshed.messages == []
    assert refreshed.title == "New conversation"


class BadgeEvidence:
    def search(self, **kwargs):
        return [{
            "document_id": 1, "filename": "fixture.pdf", "chunk_id": 7,
            "page_start": 1, "page_end": 1, "score": 0.9,
            "text": "The badge is violet.",
        }]


@pytest.mark.parametrize("failure", ["malformed", "timeout"])
def test_generation_failure_leaves_no_turn_and_allows_explicit_retry(
    db_session, test_workspace, failure,
):
    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=RAGService(search_service=BadgeEvidence()),
        ollama_client=FakeOllamaClient(),
    )
    conversation_id = service.create_conversation().id
    question = "What is the badge color?"
    request = httpx.Request("POST", "http://localhost/api/generate")
    invalid = (
        httpx.Response(200, json={"response": None}, request=request)
        if failure == "malformed"
        else httpx.ReadTimeout("upstream read timed out", request=request)
    )
    verdict = {"status": "supported", "rationale": "Direct support.", "evidence_ids": ["S1"]}
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = [
            invalid,
            httpx.Response(200, json={"response": "The badge is violet [S1]."}, request=request),
            httpx.Response(200, json={"response": json.dumps(verdict)}, request=request),
        ]
        with pytest.raises(RAGError, match="Answer generation failed"):
            service.send_message(conversation_id, question)
        assert service.get_conversation(conversation_id).messages == []
        assert service.get_conversation(conversation_id).title == "New conversation"
        service.send_message(conversation_id, question)

    messages = service.get_conversation(conversation_id).messages
    assert [(message.role, message.content) for message in messages] == [
        ("user", question),
        ("assistant", "The badge is violet [S1]."),
    ]
    assert messages[1].citations[0]["chunk_id"] == 7


def test_failed_pair_commit_rolls_back_both_messages_and_title(db_session, test_workspace):
    service = ConversationService(
        db=db_session, workspace_id=test_workspace.id, rag_service=FakeRAGService(),
        ollama_client=FakeOllamaClient(),
    )
    conversation_id = service.create_conversation().id

    def fail_after_inserting_pair(session, _):
        assert {item.role for item in session.new if isinstance(item, ConversationMessage)} == {
            "user", "assistant",
        }
        raise OperationalError("synthetic write failure", {}, RuntimeError())

    event.listen(db_session, "after_flush", fail_after_inserting_pair, once=True)
    with pytest.raises(OperationalError, match="synthetic write failure"):
        service.send_message(conversation_id, "Synthetic turn")

    with Session(db_session.get_bind()) as observer:
        assert observer.query(ConversationMessage).count() == 0
        assert observer.get(Conversation, conversation_id).title == "New conversation"
    service.send_message(conversation_id, "Synthetic turn")
    assert [m.role for m in service.get_conversation(conversation_id).messages] == [
        "user", "assistant",
    ]


def test_overlapping_turns_and_ambiguous_replay_have_distinct_persistence(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'overlap.sqlite3'}")
    barrier = Barrier(2, timeout=5)

    class OverlappingRAG(FakeRAGService):
        def answer(self, workspace_id, question, limit):
            barrier.wait()
            if question == "Timed out":
                raise RAGError()
            return super().answer(workspace_id, question, limit)

    def build_service(db, rag):
        return ConversationService(
            db=db, workspace_id=workspace_id, rag_service=rag,
            ollama_client=FakeOllamaClient(),
        )

    def send(question):
        with Session(engine) as db:
            return build_service(db, OverlappingRAG()).send_message(conversation_id, question)

    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(email="overlap@example.test", display_name="Overlap test")
            db.add(user)
            db.flush()
            workspace = Workspace(name="Overlap test", owner_id=user.id)
            db.add(workspace)
            db.commit()
            workspace_id = workspace.id
            conversation_id = build_service(db, FakeRAGService()).create_conversation().id

        with ThreadPoolExecutor(max_workers=2) as pool:
            failed = pool.submit(send, "Timed out")
            succeeded = pool.submit(send, "Successful turn")
            with pytest.raises(RAGError):
                failed.result(timeout=10)
            succeeded.result(timeout=10)  # Simulate a committed response the caller does not use.

        with Session(engine) as db:
            service = build_service(db, FakeRAGService())
            before = service.get_conversation(conversation_id).messages
            assert [(m.role, m.content) for m in before] == [
                ("user", "Successful turn"), ("assistant", "Evidence-grounded answer."),
            ]
            service.send_message(conversation_id, "Successful turn")
            after = service.get_conversation(conversation_id).messages
            assert [(m.role, m.content) for m in after] == [
                (m.role, m.content) for m in before
            ] * 2
            assert len({m.id for m in after}) == 4
    finally:
        engine.dispose()


def test_recent_history_returns_latest_eight_in_chronological_order(
    db_session,
    test_workspace,
):
    service = ConversationService(
        db=db_session,
        workspace_id=test_workspace.id,
        rag_service=FakeRAGService(),
        ollama_client=FakeOllamaClient(),
    )

    conversation = service.create_conversation("History limit test")

    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

    messages = [
        ConversationMessage(
            conversation_id=conversation.id,
            role="user" if index % 2 == 0 else "assistant",
            content=f"message-{index}",
            citations=[],
            created_at=base_time + timedelta(seconds=index),
        )
        for index in range(12)
    ]

    db_session.add_all(messages)
    db_session.commit()

    recent_history = service._get_recent_history(conversation.id)

    assert len(recent_history) == 8
    assert [message.content for message in recent_history] == [
        f"message-{index}"
        for index in range(4, 12)
    ]

