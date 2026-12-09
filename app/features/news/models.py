from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class NewsArticleRecord(Base):
    """A globally collected article, shared by all users."""

    __tablename__ = "news_articles"
    __table_args__ = (
        UniqueConstraint("url_hash", name="uq_news_articles_url_hash"),
        UniqueConstraint("source", "external_id", name="uq_news_articles_source_external_id"),
        Index("ix_news_articles_published_at", "published_at"),
        Index("ix_news_articles_source_published_at", "source", "published_at"),
        Index("ix_news_articles_category_published_at", "category", "published_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    # sha256 of the normalized URL, used for cross-source de-duplication.
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(255))

    points: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    comments: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # Lowercased space-joined tags so topic filters can match them in SQL.
    tags_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    category: Mapped[str] = mapped_column(String(64), nullable=False)
    # "rules" (keyword fallback) or "ai" (Ollama).
    category_source: Mapped[str] = mapped_column(String(16), nullable=False, default="rules")

    summary: Mapped[str | None] = mapped_column(Text)
    takeaways: Mapped[list[str] | None] = mapped_column(JSON)
    why_useful: Mapped[str | None] = mapped_column(Text)
    ai_model: Mapped[str | None] = mapped_column(String(100))
    summarized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SavedArticle(Base):
    """A user's bookmark. Removing it never deletes the article itself."""

    __tablename__ = "news_saved_articles"
    __table_args__ = (
        UniqueConstraint("user_email", "article_id", name="uq_news_saved_user_article"),
        Index("ix_news_saved_user_created", "user_email", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The app has no users table; JWT "sub" (email) identifies the user.
    user_email: Mapped[str] = mapped_column(String(255), nullable=False)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NewsCollectionRun(Base):
    """Audit row for each collection run; also acts as a run lock."""

    __tablename__ = "news_collection_runs"
    __table_args__ = (
        # At most one run may be "running" at a time.
        Index(
            "uq_news_collection_runs_one_running",
            "status",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        Index("ix_news_collection_runs_started_at", "started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)  # manual | scheduled
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # running | succeeded | partial | failed
    triggered_by: Mapped[str | None] = mapped_column(String(255))
    topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
