from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_workspace
from app.db.session import get_db
from app.models import Workspace
from app.schemas.search import SearchRequest, SearchResponse
from app.services.search_service import EmptySearchQueryError, SearchService, WorkspaceNotFoundError

router = APIRouter(prefix="/search", tags=["Search"])


@router.post("", response_model=SearchResponse)
def semantic_search(
    request: SearchRequest,
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    try:
        service = SearchService()

        results = service.search(
            db=db,
            workspace_id=workspace.id,
            query=request.query,
            limit=request.limit,
        )

        return SearchResponse(
            query=request.query,
            results=results,
            result_count=len(results),
        )

    except WorkspaceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Workspace not found.") from exc

    except EmptySearchQueryError as exc:
        raise HTTPException(status_code=404, detail="Search query cannot be empty.") from exc
