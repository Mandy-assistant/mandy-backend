import hashlib
import html
import re
from datetime import datetime, timezone
from time import struct_time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.core.config import settings
from app.integrations.news.schemas import NewsProviderError

MAX_DESCRIPTION_LENGTH = 1000

_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_TRACKING_PARAMS = {"ref", "ref_src", "fbclid", "gclid", "mc_cid", "mc_eid"}


def clean_text(value: str | None, max_length: int = MAX_DESCRIPTION_LENGTH) -> str:
    """Strip HTML tags and entities, collapse whitespace, and truncate."""

    if not value:
        return ""

    text = html.unescape(_TAG_RE.sub(" ", value))
    text = _SPACE_RE.sub(" ", text).strip()

    if len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"

    return text


def is_relevant(title: str, description: str | None, query: str) -> bool:
    """True when every query keyword appears as a whole word in the text."""

    searchable_text = f"{title} {description or ''}".lower()
    keywords = query.lower().split()

    if not keywords:
        return True

    return all(
        re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", searchable_text)
        for keyword in keywords
    )


def normalize_url(url: str) -> str:
    """Canonical form of a URL used for duplicate detection only.

    The original URL is always stored and returned unchanged.
    """

    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    if scheme == "http":
        scheme = "https"

    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    host = host.removesuffix(":443").removesuffix(":80")

    path = parts.path.rstrip("/") or "/"

    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_PARAMS
    )

    return urlunsplit((scheme, host, path, urlencode(query), ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


def parse_datetime(value: Any) -> datetime | None:
    """Parse ISO strings, unix timestamps or time.struct_time into aware UTC."""

    if value is None or value == "":
        return None

    try:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, struct_time):
            parsed = datetime(*value[:6], tzinfo=timezone.utc)
        elif isinstance(value, (int, float)):
            parsed = datetime.fromtimestamp(value, tz=timezone.utc)
        else:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError, OverflowError):
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def to_int(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def new_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=settings.NEWS_HTTP_TIMEOUT_SECONDS,
        follow_redirects=True,
        headers={"User-Agent": settings.NEWS_USER_AGENT},
    )


async def get_json(
    client: httpx.AsyncClient,
    source: str,
    url: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    """GET a JSON document, converting transport and HTTP failures into
    NewsProviderError so the collector can isolate a failing provider."""

    response = await get_response(client, source, url, params=params, headers=headers)

    try:
        return response.json()
    except ValueError as exc:
        raise NewsProviderError(source, "Response was not valid JSON") from exc


async def get_response(
    client: httpx.AsyncClient,
    source: str,
    url: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    try:
        response = await client.get(url, params=params, headers=headers)
    except httpx.TimeoutException as exc:
        raise NewsProviderError(source, "Request timed out") from exc
    except httpx.HTTPError as exc:
        raise NewsProviderError(source, f"Request failed: {type(exc).__name__}") from exc

    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After")
        detail = f" (retry after {retry_after}s)" if retry_after else ""
        raise NewsProviderError(source, f"Rate limited{detail}")

    if response.status_code >= 400:
        raise NewsProviderError(source, f"HTTP {response.status_code}")

    return response
