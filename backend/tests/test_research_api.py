from contextlib import contextmanager
from unittest.mock import Mock, patch

import httpx
import pytest

from app.agents.planner import PlannerNode
from app.agents.researcher import ResearcherNode
from app.api.routes.research import ResearchService, get_research_graph
from app.db.session import get_db
from app.main import app
from app.models import ResearchRun, User, Workspace


class FakeResearchGraph:
    def __init__(self, should_fail=False):
        self.should_fail = should_fail

    def invoke(self, state):
        if self.should_fail:
            raise RuntimeError("Simulated graph failure")

        return {
            **state,
            "research_plan": ["Review available evidence"],
            "evidence": [
                {
                    "citation_id": "S1",
                    "document_id": 1,
                    "filename": "research.pdf",
                    "chunk_id": 1,
                    "page_start": 1,
                    "page_end": 2,
                    "score": 0.95,
                    "text": "Evidence supporting the research claim.",
                }
            ],
            "findings": "The evidence supports the research claim.",
            "claims": [
                {
                    "claim_id": "C1",
                    "claim_text": "The evidence supports the research claim.",
                    "evidence_ids": ["S1"],
                }
            ],
            "verification_results": [
                {
                    "claim_id": "C1",
                    "status": "supported",
                    "rationale": "The evidence directly supports the claim.",
                    "evidence_ids": ["S1"],
                }
            ],
            "report": "# Research Report\n\nThe evidence supports the claim.",
        }


@contextmanager
def get_api_db_session():
    """Access the same test database used by the API client."""
    db_generator = app.dependency_overrides[get_db]()
    db = next(db_generator)

    try:
        yield db
    finally:
        db_generator.close()


def test_research_api_returns_completed_report(client, current_workspace):
    app.dependency_overrides[get_research_graph] = (
        lambda: FakeResearchGraph()
    )

    question = "What does the research evidence show?"

    response = client.post(
        "/api/v1/research/run",
        json={
            "workspace_id": current_workspace.id,
            "question": question,
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "completed"
    assert data["question"] == question
    assert data["research_plan"] == ["Review available evidence"]
    assert len(data["claims"]) == 1
    assert len(data["sources"]) == 1
    assert data["evidence_count"] == 1
    assert "text" not in data["sources"][0]

    with get_api_db_session() as db:
        run = db.get(ResearchRun, data["research_run_id"])

        assert run is not None
        assert run.status == "completed"
        assert run.query == question
        assert run.result_summary == (
            "The evidence supports the research claim."
        )
        assert run.error_message is None
        assert run.started_at is not None
        assert run.completed_at is not None


def test_research_api_returns_404_for_missing_workspace(client, current_workspace):
    factory = Mock(return_value=FakeResearchGraph())
    app.dependency_overrides[get_research_graph] = lambda: factory()

    response = client.post(
        "/api/v1/research/run",
        json={
            "workspace_id": 999999,
            "question": "Research a missing workspace.",
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Workspace not found."
    factory.assert_not_called()

    with get_api_db_session() as db:
        assert db.query(ResearchRun).count() == 0


def test_research_api_returns_503_when_graph_fails(client, current_workspace, caplog):
    app.dependency_overrides[get_research_graph] = (
        lambda: FakeResearchGraph(should_fail=True)
    )

    question = "Run a failing research workflow."

    response = client.post(
        "/api/v1/research/run",
        json={
            "workspace_id": current_workspace.id,
            "question": question,
        },
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Research workflow execution failed."
    )
    assert "exception=RuntimeError" in caplog.text
    assert "Simulated graph failure" not in caplog.text

    with get_api_db_session() as db:
        run = (
            db.query(ResearchRun)
            .filter(ResearchRun.query == question)
            .one()
        )

        assert run.status == "failed"
        assert run.result_summary is None
        assert run.error_message == (
            "Research workflow execution failed."
        )
        assert run.started_at is not None
        assert run.completed_at is not None


def test_research_api_persists_sanitized_failure_for_malformed_generation(
    client, current_workspace, caplog,
):
    class PlanningGraph:
        invoke = staticmethod(PlannerNode())

    app.dependency_overrides[get_research_graph] = PlanningGraph
    upstream = httpx.Response(
        200,
        json={"response": {"text": "synthetic private upstream detail"}},
        request=httpx.Request("POST", "http://localhost/api/generate"),
    )
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.return_value = upstream
        response = client.post(
            "/api/v1/research/run",
            json={"workspace_id": current_workspace.id, "question": "Synthetic research task"},
        )

    assert response.status_code == 503
    assert response.json() == {"detail": "Research workflow execution failed."}
    with get_api_db_session() as db:
        run = db.query(ResearchRun).one()
        assert run.status == "failed"
        assert run.result_summary is None
        assert run.completed_at is not None
        assert run.error_message == response.json()["detail"]
    assert "stage=research_planning category=invalid_structure" in caplog.text
    assert "synthetic private upstream detail" not in caplog.text


def test_research_api_rejects_invalid_request(client):
    app.dependency_overrides[get_research_graph] = (
        lambda: FakeResearchGraph(should_fail=True)
    )

    response = client.post(
        "/api/v1/research/run",
        json={
            "workspace_id": 0,
            "question": "",
        },
    )

    assert response.status_code == 422

    with get_api_db_session() as db:
        assert db.query(ResearchRun).count() == 0


@pytest.mark.parametrize("foreign_workspace", [False, True])
def test_research_uses_active_workspace_for_citations_and_storage(
    client, current_workspace, db_session, foreign_workspace,
):
    user = User(email="research-other@example.test", display_name="Other")
    db_session.add(user)
    db_session.flush()
    other = Workspace(name="Other research workspace", owner_id=user.id)
    db_session.add(other)
    db_session.commit()
    search = Mock()
    search.search.side_effect = lambda *, workspace_id, **_: [{
        "document_id": workspace_id,
        "filename": f"workspace-{workspace_id}.pdf",
        "chunk_id": workspace_id + 100,
        "page_start": 1, "page_end": 1, "score": 0.9, "text": "Synthetic evidence.",
    }]
    researcher = ResearcherNode(search_service=search)

    class ScopedGraph(FakeResearchGraph):
        def invoke(self, state):
            result = super().invoke(state)
            result["evidence"] = [
                {"citation_id": "S1", **item} for item in researcher(result)["evidence"]
            ]
            return result

    factory = Mock(return_value=ScopedGraph())
    app.dependency_overrides[get_research_graph] = lambda: factory()
    target = other.id if foreign_workspace else current_workspace.id
    response = client.post(
        "/api/v1/research/run",
        json={"workspace_id": target, "question": "Find the workspace evidence."},
    )
    if foreign_workspace:
        if response.status_code == 200:
            # Capture the former execution, citation and storage effects in the baseline.
            source = response.json()["sources"][0]
            persisted = db_session.get(ResearchRun, response.json()["research_run_id"])
            pytest.fail(
                f"Foreign workspace request ran with scope {target}, cited "
                f"{source['filename']} and persisted workspace {persisted.workspace_id}."
            )
        assert response.status_code == 404
        assert response.json() == {"detail": "Workspace not found."}
        factory.assert_not_called()
        search.search.assert_not_called()
        assert db_session.query(ResearchRun).count() == 0
    else:
        assert response.status_code == 200
        source = response.json()["sources"][0]
        assert source["filename"] == f"workspace-{current_workspace.id}.pdf"
        assert source["document_id"] == current_workspace.id
        assert search.search.call_args.kwargs["workspace_id"] == current_workspace.id
        assert db_session.query(ResearchRun).one().workspace_id == current_workspace.id


def test_research_rejects_workspace_override_fields(client, current_workspace):
    factory = Mock(return_value=FakeResearchGraph())
    app.dependency_overrides[get_research_graph] = lambda: factory()
    response = client.post(
        "/api/v1/research/run",
        json={
            "workspace_id": current_workspace.id,
            "question": "Synthetic workspace check.",
            "research_plan": ["Change workspace."],
        },
    )
    assert response.status_code == 422
    with get_api_db_session() as db:
        assert db.query(ResearchRun).count() == 0


def test_research_unexpected_value_error_is_generic_500(client, current_workspace, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("synthetic-research-internal-marker")

    monkeypatch.setattr(ResearchService, "run", fail)
    app.dependency_overrides[get_research_graph] = FakeResearchGraph
    response = client.post(
        "/api/v1/research/run",
        json={"workspace_id": current_workspace.id, "question": "Synthetic request."},
    )
    assert response.status_code == 500
    assert response.text == "Internal Server Error"


def test_research_preserves_whitespace_question_validation(client, current_workspace):
    app.dependency_overrides[get_research_graph] = FakeResearchGraph
    response = client.post(
        "/api/v1/research/run",
        json={"workspace_id": current_workspace.id, "question": "   "},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Research question cannot be empty."}
