"""Read-only, bounded checks for application dependencies."""

import asyncio
from contextlib import asynccontextmanager
from functools import partial
import logging

from alembic.config import Config
import httpx
import psycopg
from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse
from sqlalchemy import make_url

from app.core.config import settings
from app.core.startup import ALEMBIC_INI, StartupError, migration_head, verify_startup_assets
from app.vector_store.collection import COLLECTION_NAME, IncompatibleCollection, missing_indexes


PROBE_TIMEOUT = 4
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    app.state.readiness_probe = None
    app.state.readiness_operations = {}
    app.state.migration_head = migration_head(Config(str(ALEMBIC_INI)))
    app.state.model_assets = "unverified"
    if settings.model_assets_dir is not None or settings.managed_startup:
        try:
            await asyncio.to_thread(verify_startup_assets)
        except StartupError as exc:
            app.state.model_assets = "invalid"
            logger.error("%s", exc)
        else:
            app.state.model_assets = "ready"
    try:
        yield
    finally:
        probe = app.state.readiness_probe
        if probe is not None and not probe.done():
            probe.cancel()
            await asyncio.gather(probe, return_exceptions=True)
        outstanding = [task for task in app.state.readiness_operations.values() if not task.done()]
        if outstanding:
            for task in outstanding:
                task.cancel()
            _, remaining = await asyncio.wait(outstanding, timeout=PROBE_TIMEOUT)
            if remaining:
                logger.warning("Readiness dependency cleanup still pending at shutdown")


async def check_postgres(head: str) -> str:
    url = make_url(settings.database_url)
    if url.drivername != "postgresql+psycopg":
        return "unconfigured"
    conninfo = url.set(drivername="postgresql").render_as_string(hide_password=False)
    connection = await psycopg.AsyncConnection.connect(
        conninfo, autocommit=True, connect_timeout=2, tcp_user_timeout=3000,
        options="-c default_transaction_read_only=on -c statement_timeout=2000",
    )
    try:
        cursor = await connection.execute("SELECT version_num FROM alembic_version")
        return "ready" if await cursor.fetchall() == [(head,)] else "schema_mismatch"
    except psycopg.errors.UndefinedTable:
        return "schema_mismatch"
    finally:
        await connection.close()


async def check_qdrant() -> str:
    client = AsyncQdrantClient(
        url=settings.qdrant_url, timeout=PROBE_TIMEOUT, check_compatibility=False, trust_env=False,
    )
    try:
        info = await client.get_collection(COLLECTION_NAME)
        if info.status == models.CollectionStatus.RED:
            return "unavailable"
        return "indexes_missing" if missing_indexes(info) else "ready"
    except IncompatibleCollection:
        return "incompatible"
    except UnexpectedResponse as exc:
        return "collection_missing" if exc.status_code == 404 else "unavailable"
    finally:
        await client.close()


async def check_ollama() -> str:
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, trust_env=False) as client:
        response = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
        response.raise_for_status()
        return "ready" if any(
            model["name"] == settings.ollama_model for model in response.json()["models"]
        ) else "model_missing"


def consume_probe_exception(task: asyncio.Task) -> None:
    if not task.cancelled():
        task.exception()


def probe_status(task: asyncio.Task) -> str:
    try:
        return task.result()
    except TimeoutError:
        return "timeout"
    except (Exception, asyncio.CancelledError):
        # Dependency errors may include URLs, credentials, or payload contents.
        return "unavailable"


async def probe_dependencies(head: str, operations: dict[str, asyncio.Task[str]]) -> dict[str, str]:
    checks = (
        ("postgres", partial(check_postgres, head)),
        ("qdrant", check_qdrant),
        ("ollama", check_ollama),
    )
    statuses = dict.fromkeys((name for name, _ in checks), "timeout")
    started = {}
    for name, check in checks:
        previous = operations.get(name)
        if previous is not None and not previous.done():
            # Cancellation from the previous response is still in progress.
            continue
        task = asyncio.create_task(check())
        task.add_done_callback(consume_probe_exception)
        operations[name] = started[name] = task

    if started:
        # wait returns pending tasks at the deadline without joining their cleanup.
        done, pending = await asyncio.wait(started.values(), timeout=PROBE_TIMEOUT)
        for task in pending:
            task.cancel()
        for name, task in started.items():
            if task in done:
                statuses[name] = probe_status(task)
    return statuses


async def check_readiness(state) -> dict:
    assets = getattr(state, "model_assets", "unverified")
    head = getattr(state, "migration_head", None)
    if head is None:
        dependencies = dict.fromkeys(("postgres", "qdrant", "ollama"), "unchecked")
    else:
        probe = state.readiness_probe
        if probe is None or probe.done():
            probe = state.readiness_probe = asyncio.create_task(probe_dependencies(head, state.readiness_operations))
        dependencies = await asyncio.shield(probe)
    ready = dependencies["postgres"] == dependencies["qdrant"] == assets == "ready"
    return {
        "status": "ready" if ready else "not_ready",
        "service": "aura-api",
        "capabilities": {"documents_and_retrieval": ready, "generation": ready and dependencies["ollama"] == "ready"},
        "dependencies": {**dependencies, "model_assets": assets},
    }
