"""Job-mail sync: checks every connected Gmail for new job-related email.

Run from a cron every 2-5 minutes (Render Cron Job, crontab):

    python -m app.workers.sync_gmail               # one incremental pass over all connections
    python -m app.workers.sync_gmail --backfill    # re-scan the last MAIL_BACKFILL_DAYS days (no pushes)
    python -m app.workers.sync_gmail --watch 120   # local development: loop every 120 s until Ctrl+C

Nothing here runs on import; the API process never schedules jobs.
Exit code: 0 when every connection synced (or was skipped because another run holds it),
1 if any failed or needs to be reconnected.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.features.mail import repository, service

logger = logging.getLogger("app.workers.sync_gmail")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync job-related Gmail messages.")
    parser.add_argument("--backfill", action="store_true", help="Re-scan recent mail; never sends pushes")
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="Keep running, syncing every SECONDS")
    return parser.parse_args(argv)


async def sync_all(session_factory: Callable[[], Session], backfill: bool = False) -> int:
    db = session_factory()
    try:
        connections = repository.active_connections(db)
        if not connections:
            logger.info("No active Gmail connections")
            return 0
        exit_code = 0
        for connection in connections:
            stats = await service.sync_connection(db, connection, force_backfill=backfill)
            logger.info(
                "%s: %s (%s) fetched=%s candidates=%s stored=%s ai=%s rules=%s notified=%s",
                connection.id, stats.status, stats.mode, stats.fetched, stats.candidates,
                stats.stored, stats.ai, stats.rules, stats.notified,
            )
            if stats.status not in ("succeeded", "skipped"):
                exit_code = 1
        return exit_code
    finally:
        db.close()


async def run(argv: list[str] | None = None, session_factory: Callable[[], Session] | None = None) -> int:
    args = _parse_args(argv)

    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal

    if not args.watch:
        return await sync_all(session_factory, backfill=args.backfill)

    interval = max(30, args.watch)
    logger.info("Watching Gmail every %ss (Ctrl+C to stop)", interval)
    backfill = args.backfill
    while True:
        await sync_all(session_factory, backfill=backfill)
        backfill = False  # only the first pass
        await asyncio.sleep(interval)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        sys.exit(asyncio.run(run()))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
