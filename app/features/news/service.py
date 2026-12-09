"""Business logic for technical news: search, persistence, AI enrichment
and scheduled/manual collection runs."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.features.news import repository
from app.features.news.collector import collect_articles, dedupe_articles
from app.features.news.constants import NewsSource
from app.features.news.models import NewsArticleRecord, NewsCollectionRun
from app.integrations.ai.ollama_client import (
    ArticleInput,
    OllamaResponseError,
    OllamaUnavailableError,
    analyze_articles,
)
from app.integrations.news.schemas import NewsArticle
from app.integrations.news.utils import new_http_client

logger = logging.getLogger(__name__)


@dataclass
class AIStats:
    requested: int = 0
    summarized: int = 0
    status: str = "skipped"  # skipped | ok | partial | unavailable


@dataclass
class SearchOutcome:
    page: repository.Page
    sources_searched: list[str]
    errors: list[dict] = field(default_factory=list)


# --- AI enrichment ------------------------------------------------------------


async def enrich_with_ai(
    db: Session,
    records: list[NewsArticleRecord],
    client: httpx.AsyncClient | None = None,
) -> AIStats:
    """Summarize and categorize records in small batches.

    Never raises for Ollama problems: articles simply keep their keyword
    category and no summary.
    """

    stats = AIStats(requested=len(records))
    if not records:
        return stats
    if not settings.OLLAMA_ENABLED:
        stats.status = "unavailable"
        return stats

    batch_size = max(1, settings.OLLAMA_BATCH_SIZE)
    had_failure = False

    for start in range(0, len(records), batch_size):
        batch = records[start : start + batch_size]
        inputs = [
            ArticleInput(title=r.title, description=r.description, source=r.source_name, tags=r.tags or [])
            for r in batch
        ]

        try:
            analyses = await analyze_articles(inputs, client=client)
        except OllamaUnavailableError as exc:
            logger.warning("Ollama unavailable, skipping AI summaries: %s", exc)
            stats.status = "unavailable" if stats.summarized == 0 else "partial"
            return stats
        except OllamaResponseError as exc:
            logger.warning("Ollama batch failed: %s", exc)
            had_failure = True
            continue

        now = datetime.now(timezone.utc)
        for index, analysis in analyses.items():
            record = batch[index]
            record.category = analysis.category
            record.category_source = "ai"
            record.summary = analysis.summary
            record.takeaways = analysis.takeaways
            record.why_useful = analysis.why_useful
            record.ai_model = settings.OLLAMA_MODEL
            record.summarized_at = now
            stats.summarized += 1

        if len(analyses) < len(batch):
            had_failure = True
        db.commit()

    stats.status = "partial" if had_failure else "ok"
    return stats


# --- Search -------------------------------------------------------------------


async def search_news(
    db: Session,
    *,
    query: str,
    sources: list[NewsSource] | None,
    category: str | None,
    page: int,
    limit: int,
    summarize: bool = False,
) -> SearchOutcome:
    """Live-fetch from providers (first page only), store the results, then
    return a stable, paginated view from the database.

    Later pages read from the database only, so paging never re-hits the
    external APIs and totals stay consistent.
    """

    errors: list[dict] = []
    searched = [s.value for s in sources] if sources else []

    if page == 1:
        # Fetch a deeper pool than one page so later pages have results.
        result = await collect_articles(query, sources, limit_per_source=min(max(limit * 3, 20), 50))
        searched = result.sources
        errors = [{"source": e.source, "message": e.message} for e in result.errors]
        upserted = repository.upsert_articles(db, result.articles)

        if summarize:
            pending = [r for r in upserted.records if r.summarized_at is None][:limit]
            await enrich_with_ai(db, pending)

    listing = repository.list_articles(
        db,
        page=page,
        limit=limit,
        topic=query,
        sources=[s.value for s in sources] if sources else None,
        category=category,
    )
    return SearchOutcome(page=listing, sources_searched=searched, errors=errors)


# --- Collection runs ----------------------------------------------------------


def start_collection(
    db: Session, *, trigger: str, topics: list[str] | None, triggered_by: str | None
) -> NewsCollectionRun:
    """Raises repository.RunAlreadyActiveError if a run is in progress."""

    clean_topics = [t.strip() for t in (topics or settings.NEWS_TOPICS) if t and t.strip()]
    return repository.start_run(
        db,
        trigger=trigger,
        topics=clean_topics,
        triggered_by=triggered_by,
        stale_minutes=settings.NEWS_REFRESH_STALE_MINUTES,
    )


async def execute_collection(
    db: Session,
    run: NewsCollectionRun,
    *,
    summarize: bool = True,
    client: httpx.AsyncClient | None = None,
) -> NewsCollectionRun:
    """Collect every topic from every enabled provider, de-duplicate, store,
    and summarize newly stored articles. Records stats on the run row."""

    if client is None:
        async with new_http_client() as own_client:
            return await execute_collection(db, run, summarize=summarize, client=own_client)

    collected: list[NewsArticle] = []
    errors: list[dict] = []
    per_topic: dict[str, int] = {}

    try:
        for topic in run.topics:
            result = await collect_articles(
                topic, limit_per_source=settings.NEWS_PER_TOPIC_LIMIT, client=client
            )
            per_topic[topic] = len(result.articles)
            collected.extend(result.articles)
            errors.extend(
                {"topic": topic, "source": e.source, "message": e.message} for e in result.errors
            )

        unique = dedupe_articles(collected)
        upserted = repository.upsert_articles(db, unique)

        ai = AIStats()
        if summarize:
            pending = repository.articles_missing_ai(
                db, limit=len(upserted.records), ids=[r.id for r in upserted.records]
            )
            ai = await enrich_with_ai(db, pending)

        stats = {
            "fetched": len(collected),
            "unique": len(unique),
            "inserted": upserted.inserted,
            "updated": upserted.updated,
            "per_topic": per_topic,
            "ai_requested": ai.requested,
            "ai_summarized": ai.summarized,
            "ai_status": ai.status,
        }

        if not collected and errors:
            status = "failed"
        elif errors or ai.status in ("partial", "unavailable"):
            status = "partial"
        else:
            status = "succeeded"

        repository.finish_run(db, run, status, stats, errors)
        logger.info("News collection run %s finished: %s %s", run.id, status, stats)

    except Exception:
        logger.exception("News collection run %s crashed", run.id)
        db.rollback()
        repository.finish_run(
            db, run, "failed", {"per_topic": per_topic},
            [*errors, {"source": "runner", "message": "Collection crashed; see server logs"}],
        )

    return run


async def execute_collection_in_background(
    session_factory: Callable[[], Session], run_id: int, summarize: bool
) -> None:
    """Entry point for FastAPI BackgroundTasks: uses its own DB session."""

    db = session_factory()
    try:
        run = db.get(NewsCollectionRun, run_id)
        if run is not None:
            await execute_collection(db, run, summarize=summarize)
    finally:
        db.close()
