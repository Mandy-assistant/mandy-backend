"""Summarization and categorization of news articles with local Ollama.

Retrieval is done deterministically by the backend; Ollama only receives
the title and description of already-fetched articles and never chooses
sources or produces URLs.
"""

import json
import logging
import re
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.config import settings

logger = logging.getLogger(__name__)

CATEGORIES = [
    "Frontend",
    "Backend",
    "AI",
    "Machine Learning",
    "DevOps",
    "Cloud",
    "Database",
    "General Technology",
]

SYSTEM_PROMPT = (
    "You are Mandy's technical news assistant. For each article you receive "
    "ONLY its title, description, source and tags. Use nothing else.\n"
    "Rules:\n"
    "- Never invent facts, numbers, names, releases, quotes or URLs.\n"
    "- If the description is empty or vague, write a summary that only "
    "restates what the title says, and keep takeaways generic.\n"
    "- summary: at most 2 sentences.\n"
    "- takeaways: 1 to 3 short technical points taken from the text. Never "
    "write a takeaway about what is missing or not mentioned; give fewer instead.\n"
    "- why_useful: one sentence on why a software developer might read it.\n"
    f"- category: exactly one of {', '.join(CATEGORIES)}.\n"
    "Return JSON only."
)

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "articles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "summary": {"type": "string"},
                    "takeaways": {"type": "array", "items": {"type": "string"}},
                    "why_useful": {"type": "string"},
                },
                "required": ["index", "category", "summary", "takeaways", "why_useful"],
            },
        }
    },
    "required": ["articles"],
}


# Small models often pad takeaways with statements about missing details.
_FILLER_RE = re.compile(
    r"\b(not (mentioned|provided|specified|stated|discussed)|no (specific|information|details|mention))\b",
    re.IGNORECASE,
)


class ArticleInput(BaseModel):
    title: str
    description: str | None = None
    source: str
    tags: list[str] = Field(default_factory=list)


class ArticleAnalysis(BaseModel):
    category: str
    summary: str
    takeaways: list[str] = Field(default_factory=list)
    why_useful: str


class _RawAnalysis(ArticleAnalysis):
    index: int


class OllamaUnavailableError(Exception):
    """Ollama could not be reached or is disabled."""


class OllamaResponseError(Exception):
    """Ollama answered, but not with usable JSON."""


async def analyze_articles(
    articles: list[ArticleInput],
    client: httpx.AsyncClient | None = None,
) -> dict[int, ArticleAnalysis]:
    """Analyze one batch. Returns a mapping of input position -> analysis.

    Items the model skipped or answered invalidly are simply missing.
    Raises OllamaUnavailableError / OllamaResponseError for whole-batch failures.
    """

    if not settings.OLLAMA_ENABLED:
        raise OllamaUnavailableError("Ollama is disabled")

    if not articles:
        return {}

    if client is None:
        async with httpx.AsyncClient(timeout=settings.OLLAMA_TIMEOUT_SECONDS) as own_client:
            return await analyze_articles(articles, own_client)

    payload_articles = [
        {
            "index": i,
            "title": a.title,
            "description": (a.description or "")[:800],
            "source": a.source,
            "tags": a.tags[:8],
        }
        for i, a in enumerate(articles)
    ]

    request = {
        "model": settings.OLLAMA_MODEL,
        "stream": False,
        "format": RESPONSE_SCHEMA,
        "options": {"temperature": 0.2},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": "Analyze these articles:\n" + json.dumps(payload_articles, ensure_ascii=False),
            },
        ],
    }

    try:
        response = await client.post(f"{settings.OLLAMA_BASE_URL}/api/chat", json=request)
    except httpx.TimeoutException as exc:
        raise OllamaUnavailableError("Ollama request timed out") from exc
    except httpx.HTTPError as exc:
        raise OllamaUnavailableError(f"Ollama unreachable: {type(exc).__name__}") from exc

    if response.status_code >= 400:
        raise OllamaUnavailableError(f"Ollama returned HTTP {response.status_code}")

    try:
        content = response.json()["message"]["content"]
        raw_items = json.loads(content).get("articles") or []
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise OllamaResponseError("Ollama returned invalid JSON") from exc

    results: dict[int, ArticleAnalysis] = {}

    for raw in raw_items:
        try:
            item = _RawAnalysis.model_validate(raw)
        except ValidationError:
            continue

        if not 0 <= item.index < len(articles) or item.category not in CATEGORIES:
            continue

        summary = item.summary.strip()
        if not summary:
            continue

        results[item.index] = ArticleAnalysis(
            category=item.category,
            summary=summary[:600],
            takeaways=[
                t.strip()[:300] for t in item.takeaways if t.strip() and not _FILLER_RE.search(t)
            ][:3],
            why_useful=item.why_useful.strip()[:300],
        )

    return results
