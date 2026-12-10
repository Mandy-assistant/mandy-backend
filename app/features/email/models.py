
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class GmailConnection(Base):
    __tablename__ = "gmail_connections"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    email: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        unique=True,
    )

    refresh_token: Mapped[str] = mapped_column(
        String(2000),
        nullable=False,
    )

    # Job-mail sync state (see app/features/mail).
    # Gmail historyId checkpoint for incremental sync; null until the first sync.
    history_id: Mapped[str | None] = mapped_column(String(32))
    # "active" or "reauth_required" (the refresh token stopped working).
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    # Set while a sync runs, so overlapping runs (cron + "Sync now") skip instead of double-processing.
    sync_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
