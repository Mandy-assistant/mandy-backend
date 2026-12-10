"""Job-mail sync: Gmail → pre-filter → Ollama (or rules) → job_emails → Web Push.

Two modes:
- backfill: the first sync, or when Gmail's history checkpoint has expired. Looks back
  MAIL_BACKFILL_DAYS and never sends pushes (they would all be old mail).
- incremental: only messages added to the inbox since the saved historyId. New job
  mail in the user's chosen categories is pushed to their devices.

Gmail is read-only here. Message bodies are only held in memory for classification.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass

from sqlalchemy.orm import Session

from app.core.config import settings
from app.features.email.models import GmailConnection
from app.features.email.service import get_gmail_refresh_token
from app.features.mail import repository
from app.features.mail.constants import CONNECTION_REAUTH, MailCategory
from app.features.mail.models import JobEmail
from app.features.mail.rules import (
    MailFacts,
    applied_confirmation,
    classify,
    could_be_job_related,
    is_job_platform,
)
from app.features.push import service as push_service
from app.integrations.ai.mail_classifier import MailClassification, MailInput, classify_mail
from app.integrations.ai.ollama_client import OllamaResponseError, OllamaUnavailableError
from app.integrations.email.gmail_client import (
    SKIP_LABELS,
    GmailAuthError,
    GmailHistoryExpiredError,
    GmailMessage,
    GmailReader,
)

logger = logging.getLogger(__name__)

ReaderFactory = Callable[[str], GmailReader]
Classifier = Callable[[MailInput], Awaitable[MailClassification]]


@dataclass
class SyncStats:
    status: str = "succeeded"  # succeeded | skipped | reauth_required | failed
    mode: str = "incremental"
    fetched: int = 0
    candidates: int = 0
    stored: int = 0
    ai: int = 0
    rules: int = 0
    notified: int = 0
    error: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _facts(message: GmailMessage) -> MailFacts:
    return MailFacts(message.from_name, message.from_email, message.subject, message.snippet, message.body)


def _correct(message: GmailMessage, result: MailClassification) -> MailClassification:
    """Deterministic fixes for the small model's known mistakes, checked on real inbox data."""

    if result.category not in (MailCategory.JOB_ALERT, MailCategory.RECRUITER_OUTREACH):
        return result
    if applied_confirmation(_facts(message)):
        # "Your application was sent to X" / "Thank you for your application" read as an alert or outreach.
        return result.model_copy(update={"category": MailCategory.APPLICATION_RECEIVED})
    if result.category == MailCategory.JOB_ALERT and not is_job_platform(message.from_email):
        # Job alerts come from job boards. Elsewhere it is a contest, newsletter or ad.
        return MailClassification(category=None)
    if result.category == MailCategory.RECRUITER_OUTREACH and not result.role:
        # Real outreach is about a specific role; without one it is marketing (masterclasses, account emails).
        return MailClassification(category=None)
    return result


async def classify_messages(
    messages: list[GmailMessage], classifier: Classifier, stats: SyncStats
) -> list[tuple[GmailMessage, MailClassification, str]]:
    """Ollama first; rules when Ollama is unavailable. Returns only job-related messages."""

    results: list[tuple[GmailMessage, MailClassification, str]] = []
    ollama_up = settings.OLLAMA_ENABLED

    for message in messages:
        classification: MailClassification | None = None
        source = "rules"
        if ollama_up:
            try:
                classification = await classifier(
                    MailInput(
                        from_name=message.from_name,
                        from_email=message.from_email,
                        subject=message.subject,
                        snippet=message.snippet,
                        body=message.body,
                    )
                )
                source = "ai"
            except OllamaUnavailableError as exc:
                # Don't wait on a dead Ollama for every message: rules for the rest of this run.
                logger.warning("Ollama unavailable, using rules for the rest of this sync: %s", exc)
                ollama_up = False
            except OllamaResponseError as exc:
                logger.info("Ollama answer unusable for one message, using rules: %s", exc)

        if classification is None:
            category = classify(_facts(message))
            classification = MailClassification(category=category)
        else:
            classification = _correct(message, classification)

        if source == "ai":
            stats.ai += 1
        else:
            stats.rules += 1

        if classification.category is not None:
            results.append((message, classification, source))
    return results


def _row(user_email: str, message: GmailMessage, result: MailClassification, source: str) -> JobEmail:
    return JobEmail(
        user_email=user_email,
        gmail_message_id=message.id,
        thread_id=message.thread_id,
        from_name=(message.from_name or "")[:255] or None,
        from_email=message.from_email[:255],
        subject=message.subject[:500],
        snippet=message.snippet[:500],
        received_at=message.received_at,
        category=str(result.category),
        category_source=source,
        company=result.company,
        role=result.role,
        summary=result.summary,
        action_needed=result.action_needed,
    )


async def sync_connection(
    db: Session,
    connection: GmailConnection,
    *,
    force_backfill: bool = False,
    reader_factory: ReaderFactory = GmailReader,
    classifier: Classifier = classify_mail,
) -> SyncStats:
    stats = SyncStats()
    user_email = connection.email.lower()

    if not repository.claim_sync(db, connection.id, settings.MAIL_SYNC_STALE_MINUTES):
        stats.status = "skipped"
        return stats

    try:
        token = get_gmail_refresh_token(db, connection.email)
        if not token:
            raise GmailAuthError("No refresh token stored")
        reader = await asyncio.to_thread(reader_factory, token)

        new_history_id: str
        ids: list[str]
        limit = settings.MAIL_SYNC_MAX_MESSAGES
        if force_backfill or not connection.history_id:
            stats.mode = "backfill"
        else:
            try:
                ids, new_history_id = await asyncio.to_thread(reader.list_added_since, connection.history_id, limit)
            except GmailHistoryExpiredError:
                logger.info("Gmail history checkpoint expired, backfilling")
                stats.mode = "backfill"

        if stats.mode == "backfill":
            # Take the checkpoint first, so mail arriving during the backfill is picked up next time.
            new_history_id = await asyncio.to_thread(reader.current_history_id)
            ids = await asyncio.to_thread(reader.list_recent, f"newer_than:{settings.MAIL_BACKFILL_DAYS}d", limit)

        known = repository.existing_message_ids(db, user_email, ids)
        messages = await asyncio.to_thread(reader.get_messages, [i for i in ids if i not in known])
        messages = [m for m in messages if not SKIP_LABELS & set(m.label_ids)]
        stats.fetched = len(messages)

        candidates = [m for m in messages if could_be_job_related(_facts(m))]
        stats.candidates = len(candidates)

        classified = await classify_messages(candidates, classifier, stats)
        stored = repository.add_emails(db, [_row(user_email, m, c, s) for m, c, s in classified])
        stats.stored = len(stored)

        if stats.mode == "incremental" and stored:
            stats.notified = await push_service.notify_new_emails(db, user_email, stored)

        repository.release_sync(db, connection.id, history_id=new_history_id, synced=True)
    except GmailAuthError as exc:
        logger.warning("Gmail needs to be reconnected for a user: %s", exc)
        stats.status = CONNECTION_REAUTH
        stats.error = "Gmail access expired or was revoked. Reconnect Gmail."
        db.rollback()
        repository.release_sync(db, connection.id, error=stats.error, status=CONNECTION_REAUTH)
    except Exception as exc:
        logger.exception("Gmail sync failed")
        stats.status = "failed"
        stats.error = f"Sync failed: {type(exc).__name__}"
        db.rollback()
        repository.release_sync(db, connection.id, error=stats.error)

    logger.info("Gmail sync %s", stats.as_dict())
    return stats


async def sync_user(db: Session, user_email: str, *, force_backfill: bool = False) -> SyncStats:
    connection = repository.get_connection(db, user_email)
    if connection is None:
        return SyncStats(status="failed", error="Gmail is not connected")
    return await sync_connection(db, connection, force_backfill=force_backfill)


async def sync_in_background(session_factory: Callable[[], Session], user_email: str, force_backfill: bool = False) -> None:
    """Entry point for FastAPI BackgroundTasks: owns its own DB session."""

    db = session_factory()
    try:
        await sync_user(db, user_email, force_backfill=force_backfill)
    finally:
        db.close()
