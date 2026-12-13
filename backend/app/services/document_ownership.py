import logging
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session


logger = logging.getLogger(__name__)
DOCUMENT_LOCK_NAMESPACE = 0x41555244


class DocumentBusyError(Exception):
    pass


class DocumentOwnershipLostError(Exception):
    pass


@contextmanager
def document_writer(request_db: Session, document_id: int):
    """Pin one PostgreSQL backend across the publication transactions."""
    engine = request_db.get_bind()
    if engine.dialect.name != "postgresql":
        # In-memory SQLite test sessions have no PostgreSQL advisory lock.
        yield request_db, lambda: None
        return

    request_db.rollback()
    key = {"namespace": DOCUMENT_LOCK_NAMESPACE, "document_id": document_id}
    with engine.connect() as connection:
        physical = connection.connection.driver_connection
        try:
            acquired = connection.scalar(
                text("SELECT pg_try_advisory_lock(:namespace, :document_id)"), key,
            )
            connection.commit()
        except BaseException:
            # The acquire may have succeeded even if its reply did not arrive.
            connection.invalidate()
            raise
        if not acquired:
            raise DocumentBusyError()

        def ensure_connection():
            if connection.invalidated or physical.closed:
                raise DocumentOwnershipLostError()

        try:
            with Session(bind=connection, autoflush=False, expire_on_commit=False) as db:
                def verify():
                    ensure_connection()
                    if db.in_transaction():
                        raise RuntimeError("Verify document ownership outside a write transaction.")
                    db.execute(text("SELECT 1"))
                    db.commit()

                yield db, verify
        except DBAPIError as exc:
            if exc.connection_invalidated or connection.invalidated:
                raise DocumentOwnershipLostError() from exc
            raise
        finally:
            try:
                ensure_connection()
                unlocked = connection.scalar(
                    text("SELECT pg_advisory_unlock(:namespace, :document_id)"), key,
                )
                connection.commit()
                if not unlocked:
                    raise DocumentOwnershipLostError()
            except (DBAPIError, DocumentOwnershipLostError):
                connection.invalidate()
                logger.warning("Discarded uncertain document writer connection document_id=%s", document_id)
