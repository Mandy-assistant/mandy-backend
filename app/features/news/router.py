from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_admin
from app.core.config import settings
from app.db.session import SessionLocal, get_db
from app.features.news import repository, service
from app.features.news.collector import enabled_sources
from app.features.news.constants import SOURCE_LABELS, NewsCategory, NewsSource
from app.features.news.models import NewsArticleRecord
from app.features.news.schemas import (
    ArticleResponse,
    CollectionRunResponse,
    FiltersResponse,
    PaginatedArticles,
    PaginatedSavedArticles,
    ProviderErrorResponse,
    RefreshRequest,
    SavedArticleResponse,
    SaveResponse,
    SearchResponse,
    SourceInfo,
)

newsRouter = APIRouter(prefix="/news", tags=["News"])

ARTICLE_NOT_FOUND = "Article not found"


def get_session_factory() -> Callable[[], Session]:
    return SessionLocal


def _to_response(record: NewsArticleRecord, saved: set[int]) -> ArticleResponse:
    response = ArticleResponse.model_validate(record)
    response.is_saved = record.id in saved
    return response


def _paginate(db: Session, user: str, page: repository.Page) -> dict:
    saved = repository.saved_ids(db, user, [r.id for r in page.items])
    return {
        "items": [_to_response(r, saved) for r in page.items],
        "page": page.page,
        "limit": page.limit,
        "total": page.total,
        "total_pages": page.total_pages,
    }


@newsRouter.get("/filters", response_model=FiltersResponse)
def get_filters(current_user: str = Depends(get_current_user)) -> FiltersResponse:
    """Sources, categories and default topics for building filter UIs."""

    enabled = set(enabled_sources())
    return FiltersResponse(
        sources=[
            SourceInfo(id=s, name=SOURCE_LABELS[s], enabled=s in enabled) for s in NewsSource
        ],
        categories=list(NewsCategory),
        topics=settings.NEWS_TOPICS,
    )


@newsRouter.get("/search", response_model=SearchResponse)
async def search_news(
    query: str = Query(..., min_length=1, max_length=100),
    source: list[NewsSource] | None = Query(None, description="Repeat to select several sources"),
    category: NewsCategory | None = None,
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=50),
    summarize: bool = Query(False, description="Summarize new results with Ollama (slower)"),
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchResponse:
    query = query.strip()
    if not query:
        raise HTTPException(status_code=422, detail="Query must not be blank")

    outcome = await service.search_news(
        db,
        query=query,
        sources=source,
        category=category.value if category else None,
        page=page,
        limit=limit,
        summarize=summarize,
    )

    return SearchResponse(
        **_paginate(db, current_user, outcome.page),
        query=query,
        sources_searched=outcome.sources_searched,
        errors=[ProviderErrorResponse(**e) for e in outcome.errors],
    )


@newsRouter.get("", response_model=PaginatedArticles)
def list_news(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    source: list[NewsSource] | None = Query(None),
    category: NewsCategory | None = None,
    topic: str | None = Query(None, max_length=100),
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedArticles:
    """Latest stored articles, newest first. Never calls external APIs."""

    listing = repository.list_articles(
        db,
        page=page,
        limit=limit,
        topic=topic,
        sources=[s.value for s in source] if source else None,
        category=category.value if category else None,
    )
    return PaginatedArticles(**_paginate(db, current_user, listing))


@newsRouter.get("/saved", response_model=PaginatedSavedArticles)
def list_saved_news(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedSavedArticles:
    listing = repository.list_saved(db, current_user, page, limit)
    items = [
        SavedArticleResponse(
            **ArticleResponse.model_validate(record).model_dump(exclude={"is_saved"}),
            is_saved=True,
            saved_at=saved_at,
        )
        for record, saved_at in listing.items
    ]
    return PaginatedSavedArticles(
        items=items,
        page=listing.page,
        limit=listing.limit,
        total=listing.total,
        total_pages=listing.total_pages,
    )


@newsRouter.post("/refresh", response_model=CollectionRunResponse, status_code=status.HTTP_202_ACCEPTED)
def refresh_news(
    background_tasks: BackgroundTasks,
    payload: RefreshRequest | None = None,
    admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
    session_factory: Callable[[], Session] = Depends(get_session_factory),
) -> CollectionRunResponse:
    """Start a collection run in the background. Poll /news/refresh/status."""

    payload = payload or RefreshRequest()
    if payload.topics is not None and not any(t.strip() for t in payload.topics):
        raise HTTPException(status_code=422, detail="At least one topic is required")

    try:
        run = service.start_collection(
            db, trigger="manual", topics=payload.topics, triggered_by=admin
        )
    except repository.RunAlreadyActiveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    background_tasks.add_task(
        service.execute_collection_in_background, session_factory, run.id, payload.summarize
    )
    return CollectionRunResponse.model_validate(run)


@newsRouter.get("/refresh/status", response_model=CollectionRunResponse)
def refresh_status(
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CollectionRunResponse:
    run = repository.latest_run(db)
    if run is None:
        raise HTTPException(status_code=404, detail="No collection runs yet")
    return CollectionRunResponse.model_validate(run)


@newsRouter.get("/{article_id}", response_model=ArticleResponse)
def get_news_article(
    article_id: int,
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ArticleResponse:
    record = repository.get_article(db, article_id)
    if record is None:
        raise HTTPException(status_code=404, detail=ARTICLE_NOT_FOUND)
    return _to_response(record, repository.saved_ids(db, current_user, [record.id]))


@newsRouter.post("/{article_id}/save", response_model=SaveResponse)
def save_news_article(
    article_id: int,
    response: Response,
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SaveResponse:
    """Idempotent: 201 when newly saved, 200 when it was already saved."""

    if repository.get_article(db, article_id) is None:
        raise HTTPException(status_code=404, detail=ARTICLE_NOT_FOUND)

    bookmark, created = repository.save_article(db, current_user, article_id)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return SaveResponse(article_id=article_id, saved=True, saved_at=bookmark.created_at)


@newsRouter.delete("/{article_id}/save", status_code=status.HTTP_204_NO_CONTENT)
def unsave_news_article(
    article_id: int,
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Idempotent: 204 whether or not the bookmark existed. The article
    itself is never deleted."""

    if repository.get_article(db, article_id) is None:
        raise HTTPException(status_code=404, detail=ARTICLE_NOT_FOUND)

    repository.unsave_article(db, current_user, article_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
