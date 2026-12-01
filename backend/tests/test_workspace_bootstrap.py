import os
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.api.dependencies import get_current_workspace
from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import User, Workspace


@pytest.fixture(autouse=True)
def development(monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")


def test_sequential_workspace_and_documents_requests_reuse_records(client, db_session):
    first = client.get("/api/v1/workspaces/current")
    assert first.status_code == 200
    user = db_session.scalars(select(User)).one()
    workspace = db_session.scalars(select(Workspace)).one()
    assert user.email == settings.development_user_email
    assert workspace.owner_id == user.id
    assert first.json()["id"] == workspace.id

    user.display_name = "Existing display name"
    db_session.commit()
    response = client.get("/api/v1/documents")
    assert response.status_code == 200
    assert response.json() == []
    assert client.get("/api/v1/workspaces/current").json() == first.json()
    db_session.expire_all()
    assert db_session.scalars(select(User)).one().display_name == "Existing display name"
    assert db_session.scalars(select(Workspace)).one().id == first.json()["id"]


def test_workspace_bootstrap_keeps_existing_commit_boundary(db_session, test_engine):
    commits = []
    event.listen(db_session, "after_commit", commits.append)
    other_user = User(email="pending@example.test", display_name="Pending")
    db_session.add(other_user)
    workspace_id = get_current_workspace(db_session).id
    assert commits == [db_session]

    with sessionmaker(bind=test_engine)() as observer:
        assert observer.scalar(select(User).where(User.email == other_user.email))
        assert observer.get(Workspace, workspace_id).name == settings.development_workspace_name


def test_non_development_keeps_workspace_and_documents_unavailable(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    for path in ("/api/v1/workspaces/current", "/api/v1/documents"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["detail"] == "Workspace bootstrap is only available in development."
    assert not db_session.scalars(select(User)).all()


@pytest.fixture
def postgres_bootstrap():
    url = os.getenv("AURA_TEST_BOOTSTRAP_DATABASE_URL")
    if not url:
        pytest.skip("Set AURA_TEST_BOOTSTRAP_DATABASE_URL to a disposable PostgreSQL database")

    schema = f"aura_bootstrap_{uuid4().hex}"
    admin = create_engine(url)
    assert admin.dialect.name == "postgresql"
    client_engine = create_engine(
        url,
        connect_args={"application_name": schema, "options": f"-c search_path={schema} -c statement_timeout=15000"},
    )
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
        Base.metadata.create_all(client_engine)
        yield admin, client_engine, schema
    finally:
        client_engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        admin.dispose()


@pytest.mark.parametrize("repetition", range(3))
@pytest.mark.parametrize("seed_user", [False, True], ids=["no-user", "existing-user"])
def test_concurrent_first_workspace_and_documents_requests(
    postgres_bootstrap, monkeypatch, seed_user, repetition,
):
    admin, engine, schema = postgres_bootstrap
    sessions = sessionmaker(bind=engine, autoflush=False)
    if seed_user:
        with sessions.begin() as db:
            db.add(User(email=settings.development_user_email, display_name="Existing user"))

    def get_test_db():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, get_test_db)
    paths = ["/api/v1/workspaces/current", "/api/v1/documents"] * 2
    table = "workspaces" if seed_user else "users"
    # SHARE allows reads but blocks INSERT. Wait for all distinct backends
    # to block before releasing, so the original reads see the empty target.
    with (
        TestClient(app, raise_server_exceptions=False) as client,
        ThreadPoolExecutor(max_workers=len(paths)) as pool,
        admin.begin() as holder,
        admin.connect().execution_options(isolation_level="AUTOCOMMIT") as monitor,
    ):
        holder.exec_driver_sql(f"LOCK TABLE {schema}.{table} IN SHARE MODE")
        requests = [pool.submit(client.get, path) for path in paths]
        deadline = monotonic() + 8
        while monitor.scalar(
            text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name AND wait_event_type = 'Lock'"),
            {"name": schema},
        ) != len(paths):
            assert monotonic() < deadline, "Four independent PostgreSQL sessions did not contend"
            sleep(0.02)

    responses = [request.result() for request in requests]
    assert [response.status_code for response in responses] == [200] * len(paths)
    with sessions() as db:
        user = db.scalars(select(User)).one()
        workspace = db.scalars(select(Workspace)).one()
        assert user.email == settings.development_user_email
        assert user.display_name == ("Existing user" if seed_user else settings.development_user_name)
        assert workspace.owner_id == user.id
        assert workspace.name == settings.development_workspace_name
        assert [response.json()["id"] for response in responses[::2]] == [workspace.id] * 2
        assert [response.json() for response in responses[1::2]] == [[], []]


def test_postgres_unrelated_integrity_error_is_propagated_and_rolled_back(postgres_bootstrap, monkeypatch):
    _, engine, _ = postgres_bootstrap
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "ALTER TABLE workspaces ADD CONSTRAINT reject_workspace_name CHECK (name <> 'Rejected')"
        )
    monkeypatch.setattr(settings, "development_workspace_name", "Rejected")
    with sessionmaker(bind=engine, autoflush=False)() as db:
        db.add(User(email="pending@example.test"))
        with pytest.raises(IntegrityError) as exc:
            get_current_workspace(db)
        assert exc.value.orig.diag.constraint_name == "reject_workspace_name"
        assert not db.in_transaction()
        assert not db.scalars(select(User)).all()
        monkeypatch.setattr(settings, "development_workspace_name", "Allowed")
        assert get_current_workspace(db).name == "Allowed"
