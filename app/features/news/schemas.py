from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.features.news.constants import NewsCategory, NewsSource


class ArticleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    title: str
    url: str
    description: str | None
    author: str | None
    source: str
    source_name: str
    published_at: datetime | None
    points: int
    comments: int
    tags: list[str]
    category: str
    category_source: str = Field(description='"ai" when categorized by Ollama, "rules" for keyword fallback')
    summary: str | None
    takeaways: list[str] | None
    why_useful: str | None
    summarized_at: datetime | None
    created_at: datetime
    extra: dict[str, Any]
    is_saved: bool = False


class SavedArticleResponse(ArticleResponse):
    saved_at: datetime


class ProviderErrorResponse(BaseModel):
    source: str
    message: str


class PaginatedArticles(BaseModel):
    items: list[ArticleResponse]
    page: int
    limit: int
    total: int
    total_pages: int


class SearchResponse(PaginatedArticles):
    query: str
    sources_searched: list[str]
    errors: list[ProviderErrorResponse]


class PaginatedSavedArticles(BaseModel):
    items: list[SavedArticleResponse]
    page: int
    limit: int
    total: int
    total_pages: int


class SaveResponse(BaseModel):
    article_id: int
    saved: bool
    saved_at: datetime


class RefreshRequest(BaseModel):
    topics: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Topics to collect. Defaults to NEWS_TOPICS.",
    )
    summarize: bool = Field(default=True, description="Generate AI summaries with Ollama")


class CollectionRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    trigger: str
    status: str
    topics: list[str]
    stats: dict[str, Any]
    errors: list[dict[str, Any]]
    started_at: datetime
    finished_at: datetime | None


class SourceInfo(BaseModel):
    id: NewsSource
    name: str
    enabled: bool


class FiltersResponse(BaseModel):
    sources: list[SourceInfo]
    categories: list[NewsCategory]
    topics: list[str]
