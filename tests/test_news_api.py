import pytest

from app.features.news import collector, repository, service
from app.features.news.constants import NewsSource
from app.integrations.ai.ollama_client import OllamaUnavailableError
from app.integrations.news.schemas import NewsProviderError
from tests.conftest import ADMIN, OTHER_USER, login
from tests.factories import article, provider

BASE = "/api/v1/news"


@pytest.fixture(autouse=True)
def fake_providers(monkeypatch):
    mapping = {s: provider() for s in NewsSource}
    mapping[NewsSource.HACKERNEWS] = provider(article(1, "Python 3.15 released"), article(2, "Python packaging"))
    mapping[NewsSource.DEVTO] = provider(article(3, "React hooks guide", source="devto", tags=["react", "python"]))
    mapping[NewsSource.REDDIT] = provider(error=NewsProviderError("reddit", "HTTP 403"))
    monkeypatch.setattr(collector, "PROVIDERS", mapping)

    async def ollama_down(inputs, client=None):
        raise OllamaUnavailableError("down")

    monkeypatch.setattr(service, "analyze_articles", ollama_down)


@pytest.fixture
def seeded(db):
    records = repository.upsert_articles(db, [
        article(10, "Python async tips"),
        article(11, "React compiler", source="devto"),
        article(12, "Kubernetes in practice", source="rss", source_name="Kubernetes Blog"),
    ]).records
    return [r.id for r in records]


@pytest.mark.parametrize("method, path", [
    ("get", BASE), ("get", f"{BASE}/search?query=python"), ("get", f"{BASE}/saved"),
    ("get", f"{BASE}/1"), ("post", f"{BASE}/1/save"), ("delete", f"{BASE}/1/save"),
    ("post", f"{BASE}/refresh"), ("get", f"{BASE}/refresh/status"), ("get", f"{BASE}/filters"),
])
def test_requires_authentication(client, method, path):
    response = getattr(client, method)(path)
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


def test_invalid_token_rejected(client):
    client.cookies.set("access_token", "garbage")
    assert client.get(BASE).status_code == 401


def test_list_pagination_and_filters(client, seeded):
    login(client)

    body = client.get(BASE, params={"limit": 2}).json()
    assert set(body) == {"items", "page", "limit", "total", "total_pages"}
    assert (body["total"], body["total_pages"], len(body["items"])) == (3, 2, 2)

    assert client.get(BASE, params={"source": "devto"}).json()["total"] == 1
    assert client.get(BASE, params={"source": ["devto", "rss"]}).json()["total"] == 2
    assert client.get(BASE, params={"category": "DevOps"}).json()["items"][0]["source_name"] == "Kubernetes Blog"
    assert client.get(BASE, params={"topic": "python"}).json()["total"] == 1

    assert client.get(BASE, params={"source": "twitter"}).status_code == 422
    assert client.get(BASE, params={"category": "Gaming"}).status_code == 422
    assert client.get(BASE, params={"limit": 0}).status_code == 422


def test_search_returns_results_and_provider_errors(client):
    login(client)
    response = client.get(f"{BASE}/search", params={"query": "python"})

    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "python"
    assert body["total"] == 3
    assert {i["source"] for i in body["items"]} == {"hackernews", "devto"}
    assert body["errors"] == [{"source": "reddit", "message": "HTTP 403"}]
    item = body["items"][0]
    assert item["summary"] is None and item["category_source"] == "rules" and item["is_saved"] is False


def test_search_source_filter_and_summarize_without_ollama(client):
    login(client)
    body = client.get(f"{BASE}/search", params={"query": "python", "source": "devto", "summarize": True}).json()
    assert body["sources_searched"] == ["devto"]
    assert [i["source"] for i in body["items"]] == ["devto"]
    assert body["errors"] == []


def test_search_validation(client):
    login(client)
    assert client.get(f"{BASE}/search").status_code == 422
    assert client.get(f"{BASE}/search", params={"query": "  "}).status_code == 422
    assert client.get(f"{BASE}/search", params={"query": "x", "limit": 51}).status_code == 422


def test_article_detail(client, seeded):
    login(client)
    body = client.get(f"{BASE}/{seeded[0]}").json()
    assert body["id"] == seeded[0] and body["title"] == "Python async tips"
    assert client.get(f"{BASE}/999999").status_code == 404
    assert client.get(f"{BASE}/abc").status_code == 422


def test_save_unsave_flow(client, seeded):
    login(client)
    article_id = seeded[1]

    first = client.post(f"{BASE}/{article_id}/save")
    assert first.status_code == 201 and first.json()["saved"] is True
    assert client.post(f"{BASE}/{article_id}/save").status_code == 200

    assert client.get(f"{BASE}/{article_id}").json()["is_saved"] is True
    saved = client.get(f"{BASE}/saved").json()
    assert saved["total"] == 1 and saved["items"][0]["id"] == article_id and "saved_at" in saved["items"][0]

    # Another user's bookmarks are separate.
    login(client, OTHER_USER)
    assert client.get(f"{BASE}/saved").json()["total"] == 0
    assert client.get(f"{BASE}/{article_id}").json()["is_saved"] is False

    login(client)
    assert client.delete(f"{BASE}/{article_id}/save").status_code == 204
    assert client.delete(f"{BASE}/{article_id}/save").status_code == 204
    assert client.get(f"{BASE}/saved").json()["total"] == 0
    assert client.get(f"{BASE}/{article_id}").status_code == 200  # article still exists

    assert client.post(f"{BASE}/999999/save").status_code == 404
    assert client.delete(f"{BASE}/999999/save").status_code == 404


def test_refresh_requires_admin(client):
    login(client, OTHER_USER)
    response = client.post(f"{BASE}/refresh")
    assert response.status_code == 403
    assert response.json() == {"detail": "Administrator access required"}


def test_refresh_fails_closed_without_admin_email(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ADMIN_EMAIL", "")
    login(client, ADMIN)
    assert client.post(f"{BASE}/refresh").status_code == 403


def test_refresh_runs_collection_and_reports_status(client):
    login(client)
    assert client.get(f"{BASE}/refresh/status").status_code == 404

    response = client.post(f"{BASE}/refresh", json={"topics": ["Python"], "summarize": True})
    assert response.status_code == 202
    assert response.json()["status"] == "running" and response.json()["topics"] == ["Python"]

    # TestClient runs background tasks before returning.
    status = client.get(f"{BASE}/refresh/status").json()
    assert status["status"] == "partial"  # reddit failed, Ollama down
    assert status["stats"]["inserted"] == 3 and status["stats"]["ai_status"] == "unavailable"
    assert client.get(BASE).json()["total"] == 3


def test_refresh_conflict_when_running(client, db):
    repository.start_run(db, "scheduled", ["Python"], None, stale_minutes=60)
    login(client)
    response = client.post(f"{BASE}/refresh")
    assert response.status_code == 409


def test_refresh_rejects_empty_topics(client):
    login(client)
    assert client.post(f"{BASE}/refresh", json={"topics": [" "]}).status_code == 422
    assert client.get(f"{BASE}/refresh/status").status_code == 404  # no run row created


def test_filters(client):
    login(client)
    body = client.get(f"{BASE}/filters").json()
    assert [s["id"] for s in body["sources"]] == ["hackernews", "devto", "reddit", "rss"]
    assert "Machine Learning" in body["categories"] and body["topics"] == ["Python", "React"]


def test_existing_routes_still_registered(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ["/api/v1/auth/send-otp", "/api/v1/auth/verify-otp", "/api/v1/connect", "/api/v1/callback"]:
        assert path in paths
