import os

# Must run before any app import: never touch the real (Neon) database or
# real secrets from .env during tests.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["JWT_SECRET_KEY"] = "test-secret-key-that-is-at-least-32-bytes"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["ADMIN_EMAIL"] = "admin@example.com"

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.http_token import create_access_token  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.features.news import models  # noqa: E402,F401
from app.features.news.router import get_session_factory  # noqa: E402
from app.main import app  # noqa: E402

ADMIN = "admin@example.com"
OTHER_USER = "someone@example.com"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def block_real_network(monkeypatch):
    """Any request that is not served by an httpx.MockTransport fails."""

    async def refuse(self, request):
        raise httpx.ConnectError(f"Network disabled in tests: {request.url}", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)


@pytest.fixture(autouse=True)
def news_settings(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAIL", ADMIN)
    monkeypatch.setattr(settings, "NEWS_ENABLED_SOURCES", ["hackernews", "devto", "reddit", "rss"])
    monkeypatch.setattr(settings, "NEWS_TOPICS", ["Python", "React"])
    monkeypatch.setattr(settings, "REDDIT_CLIENT_ID", "")
    monkeypatch.setattr(settings, "REDDIT_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "REDDIT_SUBREDDITS", ["Python", "programming"])
    monkeypatch.setattr(settings, "RSS_FEEDS", "Test Feed|https://feeds.example.com/rss")
    monkeypatch.setattr(settings, "OLLAMA_ENABLED", True)
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://ollama.test")
    monkeypatch.setattr(settings, "OLLAMA_BATCH_SIZE", 5)


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=True)
    yield factory
    engine.dispose()


@pytest.fixture
def db(session_factory):
    session = session_factory()
    yield session
    session.close()


@pytest.fixture
def client(session_factory):
    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


def login(test_client: TestClient, email: str = ADMIN) -> TestClient:
    test_client.cookies.set("access_token", create_access_token(email))
    return test_client


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))
