"""Initialize the isolated Compose dependencies in a one-shot process."""

from pathlib import Path
import sys
from time import sleep

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse
from sqlalchemy import create_engine, make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.model_assets import EMBEDDING_ID
from app.core.prepare_model_assets import verify_bundle
from app.vector_store.collection import (
    COLLECTION_NAME, PAYLOAD_INDEXES, VECTOR_SIZE, IncompatibleCollection, missing_indexes,
)


ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
CONNECT_ATTEMPTS = 8
CONNECT_TIMEOUT = 3
QDRANT_TIMEOUT = 15
# One transaction lock per PostgreSQL database for this initializer.
INITIALIZATION_LOCK = 0x41555241


class StartupError(RuntimeError):
    pass


def migration_head(config: Config) -> str:
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise StartupError("No Alembic head is packaged")
    return head


def schema_heads(connection) -> tuple[str, ...]:
    return MigrationContext.configure(connection).get_current_heads()


def verify_startup_assets() -> None:
    if settings.model_assets_dir is None:
        raise StartupError("Configure MODEL_ASSETS_DIR and explicitly prepare the model volume")
    if settings.embedding_model != EMBEDDING_ID:
        raise StartupError("Verified model assets require the approved embedding model")
    try:
        verify_bundle(settings.model_assets_dir)
    except (OSError, ValueError):
        raise StartupError("Model assets are missing or invalid; verify the prepared model volume") from None


def connect_postgres(engine):
    for attempt in range(CONNECT_ATTEMPTS):
        try:
            return engine.connect()
        except OperationalError:
            if attempt + 1 == CONNECT_ATTEMPTS:
                raise StartupError("PostgreSQL connection failed; check availability and libpq credentials") from None
            sleep(1)


def inspect_collection(client) -> list[str] | None:
    try:
        info = client.get_collection(COLLECTION_NAME)
    except UnexpectedResponse as exc:
        if exc.status_code == 404:
            return None
        raise
    if info.status == models.CollectionStatus.RED:
        raise StartupError("Qdrant reports an unhealthy collection")
    return missing_indexes(info)


def initialize_collection(client, missing: list[str] | None) -> None:
    if missing is None:
        if not client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=models.VectorParams(size=VECTOR_SIZE, distance=models.Distance.COSINE),
            timeout=QDRANT_TIMEOUT,
        ):
            raise StartupError("Qdrant did not confirm collection creation")
        missing = inspect_collection(client)
        if missing is None:
            raise StartupError("Qdrant collection is missing after creation")
    for field in missing:
        result = client.create_payload_index(
            collection_name=COLLECTION_NAME,
            field_name=field,
            field_schema=PAYLOAD_INDEXES[field],
            wait=True,
            timeout=QDRANT_TIMEOUT,
        )
        if result.status != models.UpdateStatus.COMPLETED:
            raise StartupError(f"Qdrant did not complete payload index creation: {field}")
    if inspect_collection(client) != []:
        raise StartupError("Qdrant collection or required payload indexes are missing")


def initialize() -> str:
    verify_startup_assets()
    config = Config(str(ALEMBIC_INI))
    head = migration_head(config)
    url = make_url(settings.database_url)
    if url.drivername != "postgresql+psycopg":
        raise StartupError("Initialization requires the PostgreSQL psycopg database URL")
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": CONNECT_TIMEOUT, "tcp_user_timeout": 5000},
    )
    try:
        with connect_postgres(engine) as connection, connection.begin():
            connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            connection.exec_driver_sql("SET LOCAL statement_timeout = '30s'")
            if not connection.exec_driver_sql(
                "SELECT pg_try_advisory_xact_lock(%s)", (INITIALIZATION_LOCK,),
            ).scalar_one():
                raise StartupError("Another AURA initializer holds the database lock")

            client = QdrantClient(
                url=settings.qdrant_url, timeout=QDRANT_TIMEOUT, check_compatibility=False, trust_env=False,
            )
            try:
                phase = "Qdrant prerequisites"
                missing = inspect_collection(client)
                phase = "Alembic migration"
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
                if schema_heads(connection) != (head,):
                    raise StartupError("PostgreSQL did not reach the packaged Alembic head")
                phase = "Qdrant initialization"
                initialize_collection(client, missing)
            except (IncompatibleCollection, StartupError) as exc:
                raise StartupError(str(exc)) from None
            except Exception:
                raise StartupError(f"{phase} failed; inspect the dependency logs and retry after correction") from None
            finally:
                client.close()
        return head
    finally:
        engine.dispose()


def main() -> int:
    try:
        head = initialize()
    except StartupError as exc:
        print(f"AURA initialization failed: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("AURA initialization failed before completion; inspect the dependency logs", file=sys.stderr)
        return 1
    print(f"AURA initialization complete at Alembic revision {head}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
