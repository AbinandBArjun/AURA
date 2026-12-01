from fastapi import APIRouter, Request, Response

from app.core.readiness import check_readiness

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    return {"status": "ok", "service": "aura-api"}


@router.get("/ready", responses={503: {"description": "Core dependencies are unavailable"}})
async def ready(request: Request, response: Response):
    result = await check_readiness(request.app.state)
    if result["status"] != "ready":
        response.status_code = 503
    return result
