import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from app.core.config import settings


logger = logging.getLogger(__name__)
_generation_context: ContextVar[tuple[str, str] | None] = ContextVar(
    "generation_context", default=None
)


@contextmanager
def generation_stage(stage: str) -> Iterator[None]:
    current = _generation_context.get()
    attempt_id = current[0] if current else uuid4().hex
    token = _generation_context.set((attempt_id, stage))
    try:
        yield
    finally:
        _generation_context.reset(token)


def log_generation_failure(
    category: str,
    *,
    model: str | None = None,
    started: float,
    exc: Exception | None = None,
    status: int | None = None,
) -> None:
    attempt_id, stage = _generation_context.get() or (uuid4().hex, "generate")
    logger.warning(
        "Generation failure attempt_id=%s stage=%s category=%s exception=%s "
        "upstream_status=%s elapsed_ms=%.1f model=%r",
        attempt_id,
        stage,
        category,
        type(exc).__name__ if exc is not None else "-",
        status,
        (monotonic() - started) * 1000,
        model if model is not None else settings.ollama_model,
    )
