from collections.abc import Callable
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_email
from app.core.config import settings
from app.db.session import SessionLocal, get_db
from app.features.mail import repository, service
from app.features.mail.constants import CATEGORY_LABELS, CONNECTION_REAUTH, MailCategory
from app.features.mail.schemas import (
    CategoryInfo,
    JobEmailResponse,
    JobEmailUpdate,
    MailStatus,
    MailSummary,
    PaginatedJobEmails,
    SyncStarted,
)

mailRouter = APIRouter(prefix="/mail", tags=["Job mail"])

EMAIL_NOT_FOUND = "Email not found"


def get_mail_session_factory() -> Callable[[], Session]:
    """Background syncs need their own session; overridden in tests."""
    return SessionLocal


@mailRouter.get("/status", response_model=MailStatus)
def mail_status(current_user: str = Depends(get_current_email), db: Session = Depends(get_db)) -> MailStatus:
    connection = repository.get_connection(db, current_user)
    if connection is None:
        return MailStatus(connected=False)
    return MailStatus(
        connected=True,
        email=connection.email,
        status=connection.status,
        last_synced_at=connection.last_synced_at,
        last_error=connection.last_error,
        syncing=repository.is_syncing(connection, settings.MAIL_SYNC_STALE_MINUTES),
    )


@mailRouter.post("/sync", response_model=SyncStarted, status_code=status.HTTP_202_ACCEPTED)
def start_sync(
    background_tasks: BackgroundTasks,
    current_user: str = Depends(get_current_email),
    db: Session = Depends(get_db),
    session_factory: Callable[[], Session] = Depends(get_mail_session_factory),
) -> SyncStarted:
    """Check Gmail now instead of waiting for the next scheduled sync."""

    connection = repository.get_connection(db, current_user)
    if connection is None:
        raise HTTPException(status_code=404, detail="Gmail is not connected")
    if connection.status == CONNECTION_REAUTH:
        raise HTTPException(status_code=409, detail="Reconnect Gmail first")
    if repository.is_syncing(connection, settings.MAIL_SYNC_STALE_MINUTES):
        raise HTTPException(status_code=409, detail="A sync is already running")
    last = repository.as_utc(connection.last_synced_at)
    if last and last > repository.utcnow() - timedelta(seconds=settings.MAIL_SYNC_COOLDOWN_SECONDS):
        raise HTTPException(status_code=429, detail="Synced moments ago. Try again in a few seconds.")

    background_tasks.add_task(service.sync_in_background, session_factory, current_user)
    return SyncStarted()


@mailRouter.get("/categories", response_model=list[CategoryInfo])
def list_categories(current_user: str = Depends(get_current_email)) -> list[CategoryInfo]:
    return [CategoryInfo(id=c, label=label) for c, label in CATEGORY_LABELS.items()]


@mailRouter.get("/summary", response_model=MailSummary)
def mail_summary(current_user: str = Depends(get_current_email), db: Session = Depends(get_db)) -> MailSummary:
    return MailSummary(
        unread_count=repository.unread_count(db, current_user),
        by_category=repository.counts_by_category(db, current_user),
    )


@mailRouter.get("", response_model=PaginatedJobEmails)
def list_mail(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    category: list[MailCategory] | None = Query(None, description="Repeat to select several categories"),
    unread: bool = Query(False, description="Only unread emails"),
    current_user: str = Depends(get_current_email),
    db: Session = Depends(get_db),
) -> PaginatedJobEmails:
    listing = repository.list_emails(
        db,
        current_user,
        page=page,
        limit=limit,
        categories=[str(c) for c in category] if category else None,
        unread_only=unread,
    )
    return PaginatedJobEmails(
        items=[JobEmailResponse.model_validate(e) for e in listing.items],
        page=listing.page,
        limit=listing.limit,
        total=listing.total,
        total_pages=listing.total_pages,
        unread_count=repository.unread_count(db, current_user),
    )


@mailRouter.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
def read_all(current_user: str = Depends(get_current_email), db: Session = Depends(get_db)) -> Response:
    repository.mark_all_read(db, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@mailRouter.get("/{email_id}", response_model=JobEmailResponse)
def get_mail(email_id: int, current_user: str = Depends(get_current_email), db: Session = Depends(get_db)):
    email = repository.get_email(db, current_user, email_id)
    if email is None:
        raise HTTPException(status_code=404, detail=EMAIL_NOT_FOUND)
    return JobEmailResponse.model_validate(email)


@mailRouter.patch("/{email_id}", response_model=JobEmailResponse)
def update_mail(
    email_id: int,
    payload: JobEmailUpdate,
    current_user: str = Depends(get_current_email),
    db: Session = Depends(get_db),
):
    email = repository.get_email(db, current_user, email_id)
    if email is None:
        raise HTTPException(status_code=404, detail=EMAIL_NOT_FOUND)
    return JobEmailResponse.model_validate(repository.set_read(db, email, payload.is_read))
