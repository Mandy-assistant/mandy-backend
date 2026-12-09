from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.features.news import repository
from app.features.news.models import NewsArticleRecord, NewsCollectionRun, SavedArticle
from tests.factories import article


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_upsert_inserts_and_deduplicates(db):
    first = repository.upsert_articles(db, [article(1, points=5), article(2)])
    assert (first.inserted, first.updated) == (2, 0)

    again = repository.upsert_articles(db, [
        article(1, points=50, comments=9),
        article(99, source="reddit", url="http://www.example.com/hackernews/2/?utm_source=x"),
    ])
    assert (again.inserted, again.updated) == (0, 2)
    assert count(db, NewsArticleRecord) == 2

    record = db.scalars(select(NewsArticleRecord).where(NewsArticleRecord.external_id == "1")).one()
    assert record.points == 50 and record.comments == 9
    assert record.url == "https://example.com/hackernews/1"


def test_upsert_preserves_ai_summary_and_sets_rule_category(db):
    record = repository.upsert_articles(db, [article(1, "Kubernetes operators")]).records[0]
    assert record.category == "DevOps" and record.category_source == "rules"

    record.summary = "Kept"
    db.commit()
    repository.upsert_articles(db, [article(1, "Kubernetes operators")])
    db.refresh(record)
    assert record.summary == "Kept"


def test_list_filters_and_pagination(db):
    repository.upsert_articles(db, [
        article(1, "Python async tips"),
        article(2, "React hooks", source="devto", tags=["react"]),
        article(3, "Gradient boosting", source="devto", tags=["machinelearning"]),
        article(4, "Python typing", source="reddit"),
        article(5, "Untimed python post", published_at=None),
    ])

    page = repository.list_articles(db, page=1, limit=2, topic="python")
    assert page.total == 3 and page.total_pages == 2
    assert [r.external_id for r in page.items] == ["4", "1"]  # newest first, undated last
    assert [r.external_id for r in repository.list_articles(db, page=2, limit=2, topic="python").items] == ["5"]

    assert repository.list_articles(db, page=1, limit=10, sources=["devto"]).total == 2
    assert repository.list_articles(db, page=1, limit=10, topic="machine learning").total == 1
    assert repository.list_articles(db, page=1, limit=10, category="Frontend").total == 1


def test_save_unsave_is_idempotent_and_keeps_article(db):
    record = repository.upsert_articles(db, [article(1)]).records[0]

    _, created = repository.save_article(db, "a@x.com", record.id)
    _, created_again = repository.save_article(db, "a@x.com", record.id)
    repository.save_article(db, "b@x.com", record.id)
    assert (created, created_again) == (True, False)
    assert count(db, SavedArticle) == 2

    assert repository.saved_ids(db, "a@x.com", [record.id]) == {record.id}
    assert repository.list_saved(db, "a@x.com", 1, 10).total == 1

    assert repository.unsave_article(db, "a@x.com", record.id) is True
    assert repository.unsave_article(db, "a@x.com", record.id) is False
    assert count(db, NewsArticleRecord) == 1
    assert repository.saved_ids(db, "b@x.com", [record.id]) == {record.id}


def test_run_lock_and_stale_recovery(db):
    run = repository.start_run(db, "manual", ["Python"], "admin", stale_minutes=60)
    with pytest.raises(repository.RunAlreadyActiveError):
        repository.start_run(db, "scheduled", ["Python"], None, stale_minutes=60)

    run.started_at = datetime.now(timezone.utc) - timedelta(hours=3)
    db.commit()
    fresh = repository.start_run(db, "scheduled", ["Python"], None, stale_minutes=60)

    db.refresh(run)
    assert run.status == "failed" and fresh.status == "running"
    assert count(db, NewsCollectionRun) == 2
