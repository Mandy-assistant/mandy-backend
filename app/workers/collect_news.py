"""Daily technical-news collection.

Run as a one-off process (Render Cron Job, local shell):

    python -m app.workers.collect_news              # skip if already ran today (UTC)
    python -m app.workers.collect_news --force      # run regardless
    python -m app.workers.collect_news --no-summarize
    python -m app.workers.collect_news --topics "Rust,Go"
    python -m app.workers.collect_news --backfill-summaries 50

Nothing here runs on import; the API process never schedules jobs.
Exit code: 0 on success/partial/skip, 1 on failure, 2 if a run is already active.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.features.news import repository, service

logger = logging.getLogger("app.workers.collect_news")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect technical news.")
    parser.add_argument("--force", action="store_true", help="Run even if today's run already succeeded")
    parser.add_argument("--no-summarize", action="store_true", help="Skip Ollama summaries")
    parser.add_argument("--topics", help="Comma-separated topics (default: NEWS_TOPICS)")
    parser.add_argument(
        "--backfill-summaries",
        type=int,
        metavar="N",
        help="Only summarize up to N stored articles that have no AI summary",
    )
    return parser.parse_args(argv)


async def run(argv: list[str] | None = None, session_factory: Callable[[], Session] | None = None) -> int:
    args = _parse_args(argv)

    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal

    db = session_factory()
    try:
        if args.backfill_summaries:
            records = repository.articles_missing_ai(db, limit=args.backfill_summaries)
            stats = await service.enrich_with_ai(db, records)
            logger.info("Backfill: %s/%s summarized (%s)", stats.summarized, stats.requested, stats.status)
            return 0 if stats.status != "unavailable" or not records else 1

        today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        if not args.force and repository.succeeded_scheduled_run_since(db, today):
            logger.info("News already collected today (UTC); skipping. Use --force to rerun.")
            return 0

        topics = [t.strip() for t in args.topics.split(",")] if args.topics else None
        try:
            collection = service.start_collection(db, trigger="scheduled", topics=topics, triggered_by=None)
        except repository.RunAlreadyActiveError:
            logger.warning("Another news collection run is in progress; exiting.")
            return 2

        await service.execute_collection(db, collection, summarize=not args.no_summarize)
        logger.info("Run %s finished with status %s: %s", collection.id, collection.status, collection.stats)
        for error in collection.errors:
            logger.warning("Provider error: %s", error)

        return 1 if collection.status == "failed" else 0
    finally:
        db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
