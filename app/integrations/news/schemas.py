from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class NewsArticle(BaseModel):
    """Provider-neutral article returned by every news client."""

    external_id: str
    title: str
    url: str

    # Stable provider key used for filtering: hackernews, devto, reddit, rss.
    source: str
    # Human-readable origin, e.g. "Hacker News", "r/python", "GitHub Blog".
    source_name: str

    author: str | None = None
    published_at: datetime | None = None
    description: str | None = None

    points: int = 0
    comments: int = 0
    tags: list[str] = Field(default_factory=list)

    # Source-specific extras, e.g. discussion permalink or feed URL.
    extra: dict[str, Any] = Field(default_factory=dict)


class NewsProviderError(Exception):
    """Raised when a news provider cannot return results."""

    def __init__(self, source: str, message: str):
        self.source = source
        self.message = message
        super().__init__(f"{source}: {message}")
