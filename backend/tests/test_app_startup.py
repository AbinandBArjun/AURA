import asyncio
from contextlib import suppress
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

from fastapi.testclient import TestClient
import httpx
import pytest
from qdrant_client import models
from sqlalchemy.exc import OperationalError
import yaml

from app.core import readiness, startup
from app.core.config import Settings
from app.main import app
from app.vector_store.collection import PAYLOAD_INDEXES, IncompatibleCollection


def collection(*, size=384, distance=models.Distance.COSINE, indexes=PAYLOAD_INDEXES):
    return SimpleNamespace(
        status=models.CollectionStatus.GREEN,
        config=SimpleNamespace(params=SimpleNamespace(vectors=models.VectorParams(size=size, distance=distance))),
        payload_schema={name: models.PayloadIndexInfo(data_type=kind, points=0) for name, kind in indexes.items()},
    )


def test_packaged_migration_head():
    assert startup.migration_head(startup.Config(str(startup.ALEMBIC_INI))) == "625afa44aa81"


@pytest.mark.parametrize("defect", ["size", "distance", "index", "lookup", "named"])
def test_existing_collection_conflicts_are_rejected_before_writes(defect):
    info = collection(size=128 if defect == "size" else 384,
                      distance=models.Distance.DOT if defect == "distance" else models.Distance.COSINE)
    if defect == "index":
        info.payload_schema["workspace_id"].data_type = models.PayloadSchemaType.KEYWORD
    if defect == "lookup":
        info.payload_schema["workspace_id"].params = models.IntegerIndexParams(
            type=models.IntegerIndexType.INTEGER, lookup=False, range=True,
        )
    if defect == "named":
        info.config.params.vectors = {"dense": info.config.params.vectors}
    client = Mock()
    client.get_collection.return_value = info
    with pytest.raises(IncompatibleCollection):
        startup.inspect_collection(client)
    assert [call[0] for call in client.mock_calls] == ["get_collection"]


def test_compatible_collection_adds_only_missing_index_and_reuses_everything():
    client = Mock()
    client.get_collection.side_effect = [
        collection(indexes={field: index for field, index in PAYLOAD_INDEXES.items() if field != "document_id"}),
        collection(), collection(), collection(),
    ]
    client.create_payload_index.return_value.status = models.UpdateStatus.COMPLETED
    for _ in range(2):
        startup.initialize_collection(client, startup.inspect_collection(client))
    client.create_collection.assert_not_called()
    client.delete_collection.assert_not_called()
    client.create_payload_index.assert_called_once_with(
        collection_name=startup.COLLECTION_NAME, field_name="document_id",
        field_schema=models.PayloadSchemaType.INTEGER, wait=True, timeout=startup.QDRANT_TIMEOUT,
    )


def test_collection_create_and_index_failures_propagate():
    client = Mock()
    client.create_collection.return_value = False
    with pytest.raises(startup.StartupError, match="did not confirm"):
        startup.initialize_collection(client, None)
    client.create_payload_index.assert_not_called()
    client.create_payload_index.return_value.status = models.UpdateStatus.ACKNOWLEDGED
    with pytest.raises(startup.StartupError, match="did not complete"):
        startup.initialize_collection(client, ["document_id"])


@pytest.mark.parametrize("recovers", [False, True])
def test_connection_retries_are_bounded_and_hide_error_details(monkeypatch, recovers):
    connection = object()
    error = OperationalError("", {}, RuntimeError("private diagnostic"))
    engine = Mock()
    engine.connect.side_effect = [error, connection] if recovers else error
    delay = Mock()
    monkeypatch.setattr(startup, "sleep", delay)
    if recovers:
        assert startup.connect_postgres(engine) is connection
        assert engine.connect.call_count == 2
    else:
        with pytest.raises(startup.StartupError, match="libpq credentials") as exc:
            startup.connect_postgres(engine)
        assert "private diagnostic" not in str(exc.value)
        assert engine.connect.call_count == startup.CONNECT_ATTEMPTS
    assert delay.call_count == engine.connect.call_count - 1


def test_missing_models_never_connect(monkeypatch, tmp_path):
    monkeypatch.setattr(startup, "settings", Settings(_env_file=None, model_assets_dir=tmp_path))
    connect = Mock()
    monkeypatch.setattr(startup, "create_engine", connect)
    with pytest.raises(startup.StartupError, match="missing or invalid"):
        startup.initialize()
    connect.assert_not_called()


@pytest.mark.parametrize("fault", [None, "lock", "migration", "revision", "qdrant"])
def test_initializer_orders_work_and_rolls_back_on_failure(monkeypatch, fault):
    events = Mock()
    engine = MagicMock()
    connection = engine.connect.return_value.__enter__.return_value
    tx = connection.begin.return_value
    connection.exec_driver_sql.return_value.scalar_one.return_value = fault != "lock"
    monkeypatch.setattr(startup, "settings", Settings(_env_file=None, database_url="postgresql+psycopg://postgres:5432"))
    monkeypatch.setattr(startup, "verify_startup_assets", events.assets)
    monkeypatch.setattr(startup, "create_engine", Mock(return_value=engine))
    monkeypatch.setattr(startup, "QdrantClient", Mock(return_value=events.client))
    monkeypatch.setattr(startup, "inspect_collection", events.inspect)
    monkeypatch.setattr(startup.command, "upgrade", events.upgrade)
    monkeypatch.setattr(startup, "schema_heads", events.revision)
    monkeypatch.setattr(startup, "initialize_collection", events.qdrant)
    events.inspect.return_value = []
    events.revision.return_value = ("old",) if fault == "revision" else ("625afa44aa81",)
    if fault == "migration":
        events.upgrade.side_effect = RuntimeError("private diagnostic")
    if fault == "qdrant":
        events.qdrant.side_effect = RuntimeError("private diagnostic")
    if fault is None:
        assert startup.initialize() == "625afa44aa81"
        assert tx.__exit__.call_args.args == (None, None, None)
    else:
        with pytest.raises(startup.StartupError) as exc:
            startup.initialize()
        assert "private diagnostic" not in str(exc.value)
        assert tx.__exit__.call_args.args[0] is startup.StartupError
    calls = [call[0] for call in events.mock_calls if call[0] != "client.close"]
    expected = ["assets", "inspect", "upgrade", "revision", "qdrant"]
    assert calls == expected[:{None: 5, "lock": 1, "migration": 3, "revision": 4, "qdrant": 5}[fault]]
    if fault != "lock":
        assert events.upgrade.call_args.args[0].attributes["connection"] is connection
    engine.dispose.assert_called_once()


def test_readiness_distinguishes_liveness_generation_and_recovery(monkeypatch, tmp_path):
    monkeypatch.setattr(readiness, "settings", Settings(_env_file=None, model_assets_dir=tmp_path))
    verify = Mock()
    monkeypatch.setattr(readiness, "verify_startup_assets", verify)
    postgres = AsyncMock(side_effect=["schema_mismatch", "ready", "ready"])
    qdrant = AsyncMock(side_effect=[RuntimeError("private token"), "ready", "ready"])
    ollama = AsyncMock(side_effect=["model_missing", "model_missing", "ready"])
    monkeypatch.setattr(readiness, "check_postgres", postgres)
    monkeypatch.setattr(readiness, "check_qdrant", qdrant)
    monkeypatch.setattr(readiness, "check_ollama", ollama)
    with TestClient(app) as client:
        assert client.get("/api/v1/health").json() == {"status": "ok", "service": "aura-api"}
        unavailable = client.get("/api/v1/ready")
        degraded = client.get("/api/v1/ready")
        healthy = client.get("/api/v1/ready")
    assert unavailable.status_code == 503 and "private token" not in unavailable.text
    assert unavailable.json()["dependencies"] == {
        "postgres": "schema_mismatch", "qdrant": "unavailable", "ollama": "model_missing", "model_assets": "ready",
    }
    assert degraded.status_code == 200
    assert degraded.json()["capabilities"] == {"documents_and_retrieval": True, "generation": False}
    assert healthy.json()["capabilities"] == {"documents_and_retrieval": True, "generation": True}
    verify.assert_called_once()


def test_readiness_uses_read_only_qdrant_metadata(monkeypatch):
    client = Mock()
    client.get_collection = AsyncMock(return_value=collection())
    client.close = AsyncMock()
    monkeypatch.setattr(readiness, "AsyncQdrantClient", Mock(return_value=client))
    assert asyncio.run(readiness.check_qdrant()) == "ready"
    assert [call[0] for call in client.mock_calls] == ["get_collection", "close"]


def test_postgres_readiness_uses_unpooled_read_only_libpq_connection(monkeypatch):
    cursor = AsyncMock()
    cursor.fetchall.return_value = [("head",)]
    connection = AsyncMock()
    connection.execute.return_value = cursor
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr(readiness.psycopg.AsyncConnection, "connect", connect)
    monkeypatch.setattr(readiness, "settings", Settings(_env_file=None, database_url="postgresql+psycopg://postgres:5432"))
    assert asyncio.run(readiness.check_postgres("head")) == "ready"
    assert connect.await_args.args == ("postgresql://postgres:5432",)
    assert "default_transaction_read_only=on" in connect.await_args.kwargs["options"]
    assert connect.await_args.kwargs["connect_timeout"] == 2
    assert connect.await_args.kwargs["autocommit"] is True
    connection.execute.assert_awaited_once_with("SELECT version_num FROM alembic_version")
    connection.close.assert_awaited_once()


def test_ollama_probe_only_lists_configured_model(monkeypatch):
    client = AsyncMock()
    client.get.return_value = httpx.Response(
        200, json={"models": [{"name": "qwen2.5:3b"}]}, request=httpx.Request("GET", "http://ollama/api/tags"),
    )
    client.__aenter__.return_value = client
    monkeypatch.setattr(readiness.httpx, "AsyncClient", Mock(return_value=client))
    monkeypatch.setattr(readiness, "settings", Settings(_env_file=None, ollama_base_url="http://ollama"))
    assert asyncio.run(readiness.check_ollama()) == "ready"
    client.get.assert_awaited_once_with("http://ollama/api/tags")
    client.post.assert_not_awaited()


@pytest.mark.parametrize("late_failure", [False, True])
def test_readiness_deadline_while_postgres_cancellation_is_outstanding(monkeypatch, tmp_path, late_failure):
    monkeypatch.setattr(readiness, "PROBE_TIMEOUT", 0.05)
    monkeypatch.setattr(readiness, "settings", Settings(
        _env_file=None, database_url="postgresql+psycopg://postgres:5432", model_assets_dir=tmp_path,
    ))
    monkeypatch.setattr(readiness, "verify_startup_assets", Mock())
    qdrant = AsyncMock(return_value="ready")
    monkeypatch.setattr(readiness, "check_qdrant", qdrant)
    monkeypatch.setattr(readiness, "check_ollama", AsyncMock(return_value="unavailable"))

    async def check():
        started = asyncio.Event()
        canceling = asyncio.Event()
        release_cleanup = asyncio.Event()
        closed = asyncio.Event()
        late_errors = []
        asyncio.get_running_loop().set_exception_handler(lambda _, context: late_errors.append(context))

        async def stalled_query(_):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                canceling.set()
                await release_cleanup.wait()
                if late_failure:
                    raise RuntimeError("private late driver diagnostic")
                return cursor

        cursor = AsyncMock()
        cursor.fetchall.return_value = [("625afa44aa81",)]
        stuck = SimpleNamespace(execute=AsyncMock(side_effect=stalled_query), close=AsyncMock(side_effect=closed.set))
        recovered = SimpleNamespace(execute=AsyncMock(return_value=cursor), close=AsyncMock())
        connect = AsyncMock(side_effect=[stuck, recovered])
        monkeypatch.setattr(readiness.psycopg.AsyncConnection, "connect", connect)

        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                start = monotonic()
                first = asyncio.create_task(client.get("/api/v1/ready"))
                try:
                    await asyncio.wait_for(started.wait(), 1)
                    second = asyncio.create_task(client.get("/api/v1/ready"))
                    responses = await asyncio.wait_for(asyncio.gather(first, second), 0.75)
                    assert monotonic() - start < 1  # Allow scheduling jitter, never wait for cleanup.
                    await asyncio.wait_for(canceling.wait(), 1)
                    assert responses[0].json() == responses[1].json()
                    qdrant.assert_awaited_once()
                    for response in responses + [await client.get("/api/v1/ready") for _ in range(4)]:
                        assert response.status_code == 503
                        assert response.json()["dependencies"]["postgres"] == "timeout"
                        assert "private late driver diagnostic" not in response.text
                    connect.assert_awaited_once()
                    stuck.close.assert_not_awaited()
                    assert (await client.get("/api/v1/health")).status_code == 200
                finally:
                    release_cleanup.set()
                await asyncio.wait_for(closed.wait(), 1)
                assert app.state.readiness_operations["postgres"].done()
                result = await client.get("/api/v1/ready")
                assert result.status_code == 200
                assert result.json()["capabilities"] == {"documents_and_retrieval": True, "generation": False}
                assert connect.await_count == 2
                stuck.close.assert_awaited_once()
                recovered.close.assert_awaited_once()
                assert not late_errors

    asyncio.run(check())


def test_shutdown_bounds_wait_for_cancellation_resistant_probe(monkeypatch):
    monkeypatch.setattr(readiness, "PROBE_TIMEOUT", 0.05)
    monkeypatch.setattr(readiness, "settings", Settings(_env_file=None, model_assets_dir=None, managed_startup=False))

    async def check():
        started = asyncio.Event()
        canceled = asyncio.Event()
        release_cleanup = asyncio.Event()

        async def slow_check(_):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                canceled.set()
                await release_cleanup.wait()
                raise

        monkeypatch.setattr(readiness, "check_postgres", slow_check)
        monkeypatch.setattr(readiness, "check_qdrant", AsyncMock(return_value="ready"))
        monkeypatch.setattr(readiness, "check_ollama", AsyncMock(return_value="ready"))
        lifecycle = app.router.lifespan_context(app)
        await lifecycle.__aenter__()
        request = asyncio.create_task(readiness.check_readiness(app.state))
        await asyncio.wait_for(started.wait(), 1)
        outstanding = app.state.readiness_operations["postgres"]
        try:
            await asyncio.wait_for(lifecycle.__aexit__(None, None, None), 0.75)
            assert canceled.is_set()
            assert not outstanding.done()
            with pytest.raises(asyncio.CancelledError):
                await request
        finally:
            release_cleanup.set()
            with suppress(asyncio.CancelledError):
                await outstanding

    asyncio.run(check())


def test_compose_startup_dependencies_and_mounts():
    path = Path(__file__).resolve().parents[2] / "compose.app.yml"
    services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
    assert services["frontend"]["depends_on"] == {"api": {"condition": "service_healthy"}}
    assert services["api"]["depends_on"] == {"init": {"condition": "service_completed_successfully"}}
    assert services["init"]["depends_on"] == {
        name: {"condition": "service_healthy"} for name in ("postgres", "qdrant")
    }
    assert all(services[name]["healthcheck"]["timeout"] for name in ("postgres", "qdrant", "api"))
    assert services["init"]["networks"] == ["data"]
    assert services["init"]["volumes"] == ["model_assets:/home/aura/model-assets:ro"]
    assert "restart" not in services["init"]
