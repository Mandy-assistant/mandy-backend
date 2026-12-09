"""Database operations for the news feature."""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.features.news.categorizer import categorize
from app.features.news.models import NewsArticleRecord, NewsCollectionRun, SavedArticle
from app.integrations.news.schemas import NewsArticle
from app.integrations.news.utils import url_hash


@dataclass
class UpsertResult:
    records: list[NewsArticleRecord]
    inserted: int
    updated: int


@dataclass
class Page:
    items: list
    total: int
    page: int
    limit: int

    @property
    def total_pages(self) -> int:
        return math.ceil(self.total / self.limit) if self.limit else 0


def upsert_articles(db: Session, articles: list[NewsArticle]) -> UpsertResult:
    """Insert new articles and refresh engagement counts on existing ones.

    Matching uses the normalized-URL hash or (source, external_id), the same
    keys enforced by unique constraints, so repeated or concurrent runs never
    create duplicates. AI summaries already stored are preserved.
    """

    records: list[NewsArticleRecord] = []
    inserted = updated = 0

    for article in articles:
        digest = url_hash(article.url)
        record = _find_existing(db, article, digest)

        if record is not None:
            _refresh(record, article)
            updated += 1
            records.append(record)
            continue

        record = _new_record(article, digest)
        try:
            with db.begin_nested():
                db.add(record)
        except IntegrityError:
            # A concurrent run inserted it first.
            record = _find_existing(db, article, digest)
            if record is None:
                raise
            _refresh(record, article)
            updated += 1
        else:
            inserted += 1

        records.append(record)

    db.commit()
    return UpsertResult(records=records, inserted=inserted, updated=updated)


def _find_existing(db: Session, article: NewsArticle, digest: str) -> NewsArticleRecord | None:
    return db.scalars(
        select(NewsArticleRecord)
        .where(
            or_(
                NewsArticleRecord.url_hash == digest,
                and_(
                    NewsArticleRecord.source == article.source,
                    NewsArticleRecord.external_id == article.external_id,
                ),
            )
        )
        .limit(1)
    ).first()


def _new_record(article: NewsArticle, digest: str) -> NewsArticleRecord:
    return NewsArticleRecord(
        external_id=article.external_id[:512],
        source=article.source,
        source_name=article.source_name[:255],
        title=article.title[:500],
        url=article.url,
        url_hash=digest,
        description=article.description,
        author=(article.author or "")[:255] or None,
        points=article.points,
        comments=article.comments,
        tags=article.tags,
        tags_text=" ".join(article.tags).lower(),
        extra=article.extra,
        category=categorize(article.title, article.description, article.tags).value,
        category_source="rules",
        published_at=article.published_at,
    )


def _refresh(record: NewsArticleRecord, article: NewsArticle) -> None:
    # Only update counts from the same source; another source's score for
    # the same URL is not comparable.
    if record.source == article.source:
        record.points = max(record.points, article.points)
        record.comments = max(record.comments, article.comments)
    if not record.description and article.description:
        record.description = article.description
    if not record.published_at and article.published_at:
        record.published_at = article.published_at
    if article.tags and not record.tags:
        record.tags = article.tags
        record.tags_text = " ".join(article.tags).lower()


def topic_filter(topic: str):
    """Every keyword must appear in the title, description or tags."""

    conditions = []
    for keyword in topic.lower().split():
        pattern = f"%{keyword}%"
        conditions.append(
            or_(
                func.lower(NewsArticleRecord.title).like(pattern),
                func.lower(func.coalesce(NewsArticleRecord.description, "")).like(pattern),
                NewsArticleRecord.tags_text.like(pattern),
            )
        )

    compact = "".join(ch for ch in topic.lower() if ch.isalnum())
    combined = and_(*conditions) if conditions else None

    # "machine learning" should also match the DEV.to tag "machinelearning".
    if compact and len(conditions) > 1:
        return or_(combined, NewsArticleRecord.tags_text.like(f"%{compact}%"))
    return combined


def list_articles(
    db: Session,
    *,
    page: int,
    limit: int,
    topic: str | None = None,
    sources: list[str] | None = None,
    category: str | None = None,
    article_ids: list[int] | None = None,
) -> Page:
    filters = []
    if topic and topic.strip():
        filters.append(topic_filter(topic.strip()))
    if sources:
        filters.append(NewsArticleRecord.source.in_(sources))
    if category:
        filters.append(NewsArticleRecord.category == category)
    if article_ids is not None:
        filters.append(NewsArticleRecord.id.in_(article_ids))

    total = db.scalar(select(func.count()).select_from(NewsArticleRecord).where(*filters)) or 0

    items = list(
        db.scalars(
            select(NewsArticleRecord)
            .where(*filters)
            .order_by(
                NewsArticleRecord.published_at.desc().nulls_last(),
                NewsArticleRecord.id.desc(),
            )
            .offset((page - 1) * limit)
            .limit(limit)
        )
    )

    return Page(items=items, total=total, page=page, limit=limit)


def get_article(db: Session, article_id: int) -> NewsArticleRecord | None:
    return db.get(NewsArticleRecord, article_id)


def saved_ids(db: Session, user_email: str, article_ids: list[int]) -> set[int]:
    if not article_ids:
        return set()
    return set(
        db.scalars(
            select(SavedArticle.article_id).where(
                SavedArticle.user_email == user_email,
                SavedArticle.article_id.in_(article_ids),
            )
        )
    )


def save_article(db: Session, user_email: str, article_id: int) -> tuple[SavedArticle, bool]:
    """Idempotent bookmark. Returns (bookmark, created)."""

    existing = _get_saved(db, user_email, article_id)
    if existing:
        return existing, False

    bookmark = SavedArticle(user_email=user_email, article_id=article_id)
    try:
        with db.begin_nested():
            db.add(bookmark)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _get_saved(db, user_email, article_id)
        if existing is None:
            raise
        return existing, False

    db.refresh(bookmark)
    return bookmark, True


def unsave_article(db: Session, user_email: str, article_id: int) -> bool:
    bookmark = _get_saved(db, user_email, article_id)
    if bookmark is None:
        return False
    db.delete(bookmark)
    db.commit()
    return True


def _get_saved(db: Session, user_email: str, article_id: int) -> SavedArticle | None:
    return db.scalars(
        select(SavedArticle).where(
            SavedArticle.user_email == user_email,
            SavedArticle.article_id == article_id,
        )
    ).first()


def list_saved(db: Session, user_email: str, page: int, limit: int) -> Page:
    total = db.scalar(
        select(func.count()).select_from(SavedArticle).where(SavedArticle.user_email == user_email)
    ) or 0

    rows = db.execute(
        select(NewsArticleRecord, SavedArticle.created_at)
        .join(SavedArticle, SavedArticle.article_id == NewsArticleRecord.id)
        .where(SavedArticle.user_email == user_email)
        .order_by(SavedArticle.created_at.desc(), SavedArticle.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()

    return Page(items=[(row[0], row[1]) for row in rows], total=total, page=page, limit=limit)


def articles_missing_ai(db: Session, limit: int, ids: list[int] | None = None) -> list[NewsArticleRecord]:
    query = select(NewsArticleRecord).where(NewsArticleRecord.summarized_at.is_(None))
    if ids is not None:
        query = query.where(NewsArticleRecord.id.in_(ids))
    return list(
        db.scalars(query.order_by(NewsArticleRecord.published_at.desc().nulls_last()).limit(limit))
    )


# --- Collection runs ----------------------------------------------------------


class RunAlreadyActiveError(Exception):
    pass


def start_run(
    db: Session, trigger: str, topics: list[str], triggered_by: str | None, stale_minutes: int
) -> NewsCollectionRun:
    """Create a "running" row; the partial unique index makes this a lock."""

    stale_before = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    for stale in db.scalars(
        select(NewsCollectionRun).where(
            NewsCollectionRun.status == "running",
            NewsCollectionRun.started_at < stale_before,
        )
    ):
        stale.status = "failed"
        stale.finished_at = datetime.now(timezone.utc)
        stale.errors = [*(stale.errors or []), {"source": "runner", "message": "Marked stale"}]
    db.commit()

    run = NewsCollectionRun(
        trigger=trigger,
        status="running",
        triggered_by=triggered_by,
        topics=topics,
        started_at=datetime.now(timezone.utc),
    )
    try:
        db.add(run)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise RunAlreadyActiveError("A news collection run is already in progress") from exc

    db.refresh(run)
    return run


def finish_run(db: Session, run: NewsCollectionRun, status: str, stats: dict, errors: list[dict]) -> None:
    run.status = status
    run.stats = stats
    run.errors = errors
    run.finished_at = datetime.now(timezone.utc)
    db.commit()


def latest_run(db: Session) -> NewsCollectionRun | None:
    return db.scalars(
        select(NewsCollectionRun).order_by(NewsCollectionRun.started_at.desc(), NewsCollectionRun.id.desc()).limit(1)
    ).first()


def succeeded_scheduled_run_since(db: Session, since: datetime) -> bool:
    return db.scalar(
        select(func.count())
        .select_from(NewsCollectionRun)
        .where(
            NewsCollectionRun.trigger == "scheduled",
            NewsCollectionRun.status.in_(["succeeded", "partial"]),
            NewsCollectionRun.started_at >= since,
        )
    ) > 0
