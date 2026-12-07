from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.orm import Session

from app.agents.graph import build_research_graph
from app.api.dependencies import get_current_workspace
from app.db.session import get_db
from app.models.workspace import Workspace
from app.schemas.research import ResearchRequest, ResearchResponse
from app.services.research_service import (
    EmptyResearchQuestionError,
    ResearchExecutionError,
    ResearchService,
    ResearchWorkspaceNotFoundError,
)


router = APIRouter(prefix="/research", tags=["Research"])


@lru_cache(maxsize=1)
def get_research_graph() -> CompiledStateGraph:
    """Return the cached research graph."""
    return build_research_graph()


def scope_research_request(
    request: ResearchRequest,
    workspace: Workspace = Depends(get_current_workspace),
) -> tuple[int, str]:
    if request.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return workspace.id, request.question


@router.post("/run", response_model=ResearchResponse)
def run_research(
    scope: tuple[int, str] = Depends(scope_research_request),
    db: Session = Depends(get_db),
    graph: CompiledStateGraph = Depends(get_research_graph),
):
    workspace_id, question = scope
    service = ResearchService(db=db, graph=graph)

    try:
        return service.run(
            workspace_id=workspace_id,
            question=question,
        )

    except ResearchWorkspaceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Workspace not found.") from exc

    except EmptyResearchQuestionError as exc:
        raise HTTPException(status_code=422, detail="Research question cannot be empty.") from exc

    except ResearchExecutionError as exc:
        raise HTTPException(
            status_code=503,
            detail="Research workflow execution failed.",
        ) from exc
