from unittest.mock import Mock

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import create_engine

from app.core.config import Settings
from app.vector_store import qdrant_service


@pytest.fixture
def client_factory(monkeypatch):
    factory = Mock(spec=QdrantClient)
    monkeypatch.setattr(qdrant_service, "QdrantClient", factory)
    return factory


@pytest.mark.parametrize("configured_url", ["http://store.example:7444", "http://qdrant:6333", None])
def test_default_client_uses_settings(monkeypatch, client_factory, configured_url):
    if configured_url is None:
        monkeypatch.delenv("QDRANT_URL", raising=False)
    else:
        monkeypatch.setenv("QDRANT_URL", configured_url)
    monkeypatch.setattr(qdrant_service, "settings", Settings(_env_file=None))

    service = qdrant_service.QdrantService(embedding_service=Mock())

    client_factory.assert_called_once_with(url=configured_url or "http://localhost:6333")
    assert service.client is client_factory.return_value
    assert client_factory.return_value.mock_calls == []


def test_explicit_url_takes_precedence(monkeypatch, client_factory):
    monkeypatch.setattr(qdrant_service, "settings", Settings(_env_file=None, qdrant_url="http://qdrant:6333"))

    qdrant_service.QdrantService("http://custom:7444", Mock())

    client_factory.assert_called_once_with(url="http://custom:7444")


def test_injected_client_bypasses_construction(client_factory):
    injected = Mock(spec=QdrantClient)

    service = qdrant_service.QdrantService("http://unused:6333", Mock(), client=injected)

    assert service.client is injected
    client_factory.assert_not_called()
    assert injected.mock_calls == []


def test_compose_database_url_leaves_credentials_to_libpq(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://postgres:5432")
    engine = create_engine(Settings(_env_file=None).database_url)
    try:
        args, kwargs = engine.dialect.create_connect_args(engine.url)
        assert not args
        assert kwargs["host"] == "postgres"
        assert kwargs["port"] == 5432
        assert {"dbname", "user", "password"}.isdisjoint(kwargs)
    finally:
        engine.dispose()
