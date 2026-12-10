from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.features.email.models import GmailConnection
from app.features.mail.models import JobEmail


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    """SQLite drops tzinfo; Postgres keeps it. Normalise for comparisons."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass
class Page:
    items: list[JobEmail]
    page: int
    limit: int
    total: int

    @property
    def total_pages(self) -> int:
        return (self.total + self.limit - 1) // self.limit if self.total else 0


# --- Connections ---------------------------------------------------------------


def get_connection(db: Session, user_email: str) -> GmailConnection | None:
    return db.scalar(select(GmailConnection).where(func.lower(GmailConnection.email) == user_email.lower()))


def active_connections(db: Session) -> list[GmailConnection]:
    return list(db.scalars(select(GmailConnection).where(GmailConnection.status == "active")))


def is_syncing(connection: GmailConnection, stale_minutes: int) -> bool:
    started = as_utc(connection.sync_started_at)
    return started is not None and started > utcnow() - timedelta(minutes=stale_minutes)


def claim_sync(db: Session, connection_id: int, stale_minutes: int) -> bool:
    """Atomically mark a connection as syncing. False if another run holds it."""

    now = utcnow()
    result = db.execute(
        update(GmailConnection)
        .where(
            GmailConnection.id == connection_id,
            or_(
                GmailConnection.sync_started_at.is_(None),
                GmailConnection.sync_started_at < now - timedelta(minutes=stale_minutes),
            ),
        )
        .values(sync_started_at=now)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1


def release_sync(
    db: Session,
    connection_id: int,
    *,
    history_id: str | None = None,
    error: str | None = None,
    status: str | None = None,
    synced: bool = False,
) -> None:
    values: dict = {"sync_started_at": None, "last_error": error[:500] if error else None}
    if history_id:
        values["history_id"] = history_id
    if status:
        values["status"] = status
    if synced:
        values["last_synced_at"] = utcnow()
    db.execute(
        update(GmailConnection)
        .where(GmailConnection.id == connection_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    db.commit()


# --- Job emails ----------------------------------------------------------------


def existing_message_ids(db: Session, user_email: str, message_ids: list[str]) -> set[str]:
    if not message_ids:
        return set()
    rows = db.scalars(
        select(JobEmail.gmail_message_id).where(
            JobEmail.user_email == user_email, JobEmail.gmail_message_id.in_(message_ids)
        )
    )
    return set(rows)


def add_emails(db: Session, emails: list[JobEmail]) -> list[JobEmail]:
    """Insert new rows, skipping ones that appeared meanwhile (idempotent)."""

    if not emails:
        return []
    present = existing_message_ids(db, emails[0].user_email, [e.gmail_message_id for e in emails])
    fresh = [e for e in emails if e.gmail_message_id not in present]
    db.add_all(fresh)
    db.commit()
    for email in fresh:
        db.refresh(email)
    return fresh


def list_emails(
    db: Session,
    user_email: str,
    *,
    page: int,
    limit: int,
    categories: list[str] | None = None,
    unread_only: bool = False,
) -> Page:
    conditions = [JobEmail.user_email == user_email]
    if categories:
        conditions.append(JobEmail.category.in_(categories))
    if unread_only:
        conditions.append(JobEmail.is_read.is_(False))

    total = db.scalar(select(func.count()).select_from(JobEmail).where(*conditions)) or 0
    items = db.scalars(
        select(JobEmail)
        .where(*conditions)
        .order_by(JobEmail.received_at.desc(), JobEmail.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    return Page(items=list(items), page=page, limit=limit, total=total)


def get_email(db: Session, user_email: str, email_id: int) -> JobEmail | None:
    return db.scalar(select(JobEmail).where(JobEmail.id == email_id, JobEmail.user_email == user_email))


def set_read(db: Session, email: JobEmail, is_read: bool) -> JobEmail:
    email.is_read = is_read
    db.commit()
    db.refresh(email)
    return email


def mark_all_read(db: Session, user_email: str) -> None:
    db.execute(
        update(JobEmail)
        .where(JobEmail.user_email == user_email, JobEmail.is_read.is_(False))
        .values(is_read=True)
        .execution_options(synchronize_session=False)
    )
    db.commit()


def unread_count(db: Session, user_email: str) -> int:
    return db.scalar(
        select(func.count()).select_from(JobEmail).where(JobEmail.user_email == user_email, JobEmail.is_read.is_(False))
    ) or 0


def counts_by_category(db: Session, user_email: str) -> dict[str, int]:
    rows = db.execute(
        select(JobEmail.category, func.count()).where(JobEmail.user_email == user_email).group_by(JobEmail.category)
    )
    return {category: count for category, count in rows}


def mark_notified(db: Session, email: JobEmail) -> None:
    email.notified_at = utcnow()
    db.commit()
