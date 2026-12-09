import json

import httpx
import pytest

from app.core.config import settings
from app.features.news import repository, service
from app.integrations.ai import ollama_client
from app.integrations.ai.ollama_client import ArticleInput, OllamaResponseError, OllamaUnavailableError
from tests.conftest import mock_client
from tests.factories import article

pytestmark = pytest.mark.anyio


def ollama_reply(items):
    return httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps({"articles": items})}})


def analysis(index, category="Backend"):
    return {"index": index, "category": category, "summary": f"Summary {index}",
            "takeaways": ["One", " ", "No specific details are provided.", "Two", "Three", "Four"], "why_useful": "Useful."}


async def test_analyze_sends_only_article_text_and_parses():
    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return ollama_reply([analysis(0), analysis(1, "Made Up Category"), analysis(7)])

    inputs = [ArticleInput(title="FastAPI tips", description="desc", source="DEV.to"),
              ArticleInput(title="Other", source="HN")]
    async with mock_client(handler) as client:
        results = await ollama_client.analyze_articles(inputs, client)

    assert captured["model"] == settings.OLLAMA_MODEL
    assert captured["stream"] is False and "properties" in captured["format"]
    payload = captured["messages"][1]["content"]
    assert "FastAPI tips" in payload and "http" not in payload
    assert list(results) == [0]
    assert results[0].takeaways == ["One", "Two", "Three"]


async def test_analyze_unreachable():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    async with mock_client(handler) as client:
        with pytest.raises(OllamaUnavailableError):
            await ollama_client.analyze_articles([ArticleInput(title="x", source="y")], client)


async def test_analyze_invalid_json():
    async with mock_client(lambda r: httpx.Response(200, json={"message": {"content": "not json"}})) as client:
        with pytest.raises(OllamaResponseError):
            await ollama_client.analyze_articles([ArticleInput(title="x", source="y")], client)


async def test_analyze_disabled(monkeypatch):
    monkeypatch.setattr(settings, "OLLAMA_ENABLED", False)
    with pytest.raises(OllamaUnavailableError):
        await ollama_client.analyze_articles([ArticleInput(title="x", source="y")])


async def test_enrich_updates_records(db):
    records = repository.upsert_articles(db, [article(1, "Postgres indexing"), article(2)]).records

    async with mock_client(lambda r: ollama_reply([analysis(0, "Database"), analysis(1)])) as client:
        stats = await service.enrich_with_ai(db, records, client)

    assert stats.status == "ok" and stats.summarized == 2
    db.refresh(records[0])
    assert records[0].category == "Database" and records[0].category_source == "ai"
    assert records[0].summary == "Summary 0" and records[0].summarized_at is not None


async def test_enrich_falls_back_when_ollama_down(db):
    records = repository.upsert_articles(db, [article(1, "React compiler")]).records

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    async with mock_client(handler) as client:
        stats = await service.enrich_with_ai(db, records, client)

    assert stats.status == "unavailable" and stats.summarized == 0
    db.refresh(records[0])
    assert records[0].summary is None
    assert records[0].category == "Frontend" and records[0].category_source == "rules"


async def test_enrich_skips_bad_batch_but_continues(db, monkeypatch):
    monkeypatch.setattr(settings, "OLLAMA_BATCH_SIZE", 1)
    records = repository.upsert_articles(db, [article(1), article(2)]).records
    replies = iter([httpx.Response(200, json={"message": {"content": "{bad"}}), ollama_reply([analysis(0)])])

    async with mock_client(lambda r: next(replies)) as client:
        stats = await service.enrich_with_ai(db, records, client)

    assert stats.status == "partial" and stats.summarized == 1
