from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class JobEmail(Base):
    """A job-related Gmail message. Only metadata, Gmail's snippet and the AI
    classification are stored: never the full body or attachments."""

    __tablename__ = "job_emails"
    __table_args__ = (
        UniqueConstraint("user_email", "gmail_message_id", name="uq_job_emails_user_message"),
        Index("ix_job_emails_user_received", "user_email", "received_at"),
        Index("ix_job_emails_user_category", "user_email", "category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_email: Mapped[str] = mapped_column(String(255), nullable=False)
    gmail_message_id: Mapped[str] = mapped_column(String(64), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)

    from_name: Mapped[str | None] = mapped_column(String(255))
    from_email: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    snippet: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    category: Mapped[str] = mapped_column(String(32), nullable=False)
    # "ai" (Ollama) or "rules" (keyword fallback when Ollama was unavailable).
    category_source: Mapped[str] = mapped_column(String(16), nullable=False)
    company: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str | None] = mapped_column(String(255))
    summary: Mapped[str | None] = mapped_column(String(300))
    action_needed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    # Read inside Mandy (Gmail's own read state is never changed).
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
