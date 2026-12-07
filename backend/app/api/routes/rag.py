from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_workspace
from app.models import Workspace
from app.schemas.rag import RAGRequest, RAGResponse
from app.services.rag_service import EmptyQuestionError, RAGError, RAGService
from app.services.search_service import SearchService, WorkspaceNotFoundError


router = APIRouter(prefix="/rag", tags=["RAG"])


@router.post("/answer", response_model=RAGResponse)
def generate_answer(
    request: RAGRequest,
    workspace: Workspace = Depends(get_current_workspace),
):
    try:
        service = RAGService(
            search_service=SearchService(),
        )

        result = service.answer(
            workspace_id=workspace.id,
            question=request.question,
            limit=request.limit,
        )

        return result

    except EmptyQuestionError as exc:
        raise HTTPException(status_code=404, detail="Question cannot be empty.") from exc

    except WorkspaceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Workspace not found.") from exc

    except RAGError as exc:
        raise HTTPException(
            status_code=503,
            detail=exc.public_detail,
        ) from exc
