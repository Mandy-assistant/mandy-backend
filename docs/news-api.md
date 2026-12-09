# Technical News API

Base URL: `/api/v1/news`

## Conventions

- **Authentication**: every endpoint needs the `access_token` HttpOnly cookie that `POST /api/v1/auth/verify-otp` sets. Call from the browser with `credentials: "include"`.
- **Errors**: always `{"detail": "<message>"}`. Validation errors (422) use FastAPI's standard shape, where `detail` is an array of `{loc, msg, type}`.

  | Status | Meaning |
  |---|---|
  | 401 | `Authentication required` / `Invalid or expired authentication token` |
  | 403 | `Administrator access required` (refresh only) |
  | 404 | `Article not found` / `No collection runs yet` |
  | 409 | `A news collection run is already in progress` |
  | 422 | Invalid query/body (bad `source`, `category`, `limit`, blank `query`, …) |

- **Pagination**: lists return `items`, `page`, `limit`, `total` and `total_pages`. `page` starts at 1.
- **Enums**:
  - `source`: `hackernews`, `devto`, `reddit`, `rss`. Repeat the parameter to pick several, e.g. `?source=devto&source=rss`.
  - `category`: `Frontend`, `Backend`, `AI`, `Machine Learning`, `DevOps`, `Cloud`, `Database`, `General Technology` (URL-encode the spaces).
- **Timestamps**: ISO-8601. `published_at` can be `null`.

### Article object

```json
{
  "id": 42,
  "external_id": "46203311",
  "title": "Python 3.15.3 and 3.14.11 Released with Fixes",
  "url": "https://www.python.org/downloads/release/python-3153/",
  "description": null,
  "author": "jdoe",
  "source": "hackernews",
  "source_name": "Hacker News",
  "published_at": "2026-12-09T01:57:16Z",
  "points": 152,
  "comments": 38,
  "tags": [],
  "category": "Backend",
  "category_source": "ai",
  "summary": "Python 3.15.3 and 3.14.11 have been released with bug fixes.",
  "takeaways": ["Two maintenance releases of Python are available."],
  "why_useful": "Developers running these Python versions may want to upgrade.",
  "summarized_at": "2026-12-09T06:00:41Z",
  "created_at": "2026-12-09T06:00:12Z",
  "extra": { "discussion_url": "https://news.ycombinator.com/item?id=46203311" },
  "is_saved": false
}
```

Notes for the UI:
- `url` is always the original article link. `extra.discussion_url`, when present, is the HN or Reddit thread.
- `summary`, `takeaways`, `why_useful` and `summarized_at` are `null` until Ollama has processed the article. Show the `description` instead.
- `category_source` is `"ai"` when Ollama chose the category and `"rules"` when keyword matching chose it.
- `points` means points on HN, reactions on DEV.to and score on Reddit. RSS articles always have 0.
- `extra` depends on the source. Treat it as optional display data.

---

## Endpoints

### `GET /api/v1/news/filters`
Sources, categories and default topics for building the filter controls.

```json
{
  "sources": [
    { "id": "hackernews", "name": "Hacker News", "enabled": true },
    { "id": "devto", "name": "DEV.to", "enabled": true },
    { "id": "reddit", "name": "Reddit", "enabled": true },
    { "id": "rss", "name": "RSS feeds", "enabled": true }
  ],
  "categories": ["Frontend", "Backend", "AI", "Machine Learning", "DevOps", "Cloud", "Database", "General Technology"],
  "topics": ["React", "Next.js", "Python", "FastAPI", "AI", "Machine Learning", "Backend", "DevOps", "Cloud"]
}
```

### `GET /api/v1/news`: latest stored news
Reads from the database only and never calls external APIs, so it's fast.

| Param | Type | Default | Notes |
|---|---|---|---|
| `page` | int ≥ 1 | 1 | |
| `limit` | int 1–100 | 20 | |
| `source` | enum, repeatable | all | |
| `category` | enum | all | |
| `topic` | string ≤ 100 | — | Every word must appear in the title, description or tags |

```json
{
  "items": [ { "...": "Article object" } ],
  "page": 1,
  "limit": 20,
  "total": 134,
  "total_pages": 7
}
```

### `GET /api/v1/news/search`: live search
Page 1 queries the providers live, stores what it finds and then returns results from the database. Later pages read the database only, so paging is stable and fast. Page 1 can take a few seconds.

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | string 1–100 | **required** | |
| `source` | enum, repeatable | all enabled | |
| `category` | enum | all | |
| `page` | int ≥ 1 | 1 | |
| `limit` | int 1–50 | 10 | |
| `summarize` | bool | false | Summarize new results with Ollama. This takes about 3–4 s per article |

```json
{
  "items": [ { "...": "Article object" } ],
  "page": 1,
  "limit": 10,
  "total": 23,
  "total_pages": 3,
  "query": "fastapi",
  "sources_searched": ["hackernews", "devto", "reddit", "rss"],
  "errors": [ { "source": "reddit", "message": "HTTP 403" } ]
}
```

`errors` lists providers that failed. The other providers' results are still returned, so show these as a non-blocking notice.

DEV.to has no text search. It matches on **tags** (for example `Machine Learning` → `machinelearning`). For a multi-word query that isn't a tag, it uses the first word as the tag and then filters on all the words.

### `GET /api/v1/news/{article_id}`
Returns one Article object.
Errors: 404 `Article not found`; 422 if `article_id` isn't an integer.

### `POST /api/v1/news/{article_id}/save`
No body needed. Calling it again is safe: it returns **201** when the article is newly saved and **200** when it was already saved.

```json
{ "article_id": 42, "saved": true, "saved_at": "2026-12-09T10:15:00Z" }
```
Errors: 404 if the article doesn't exist.

### `DELETE /api/v1/news/{article_id}/save`
Returns **204** with no body, whether or not a bookmark existed. Only the bookmark is removed, never the article. Errors: 404 if the article doesn't exist.

### `GET /api/v1/news/saved`
The current user's bookmarks, newest first. Params: `page` (default 1) and `limit` (1–100, default 20).

```json
{
  "items": [ { "...": "Article object", "is_saved": true, "saved_at": "2026-12-09T10:15:00Z" } ],
  "page": 1,
  "limit": 20,
  "total": 4,
  "total_pages": 1
}
```

### `POST /api/v1/news/refresh` (admin only)
Starts a collection run in the background and returns **202** straight away. Only the `ADMIN_EMAIL` user may call it; everyone else gets 403. If `ADMIN_EMAIL` isn't set, all callers get 403.

Body (optional):
```json
{ "topics": ["Rust", "WebAssembly"], "summarize": true }
```
If `topics` is left out, `NEWS_TOPICS` is used (up to 20 topics).

Response:
```json
{
  "id": 17,
  "trigger": "manual",
  "status": "running",
  "topics": ["Rust", "WebAssembly"],
  "stats": {},
  "errors": [],
  "started_at": "2026-12-09T10:20:00Z",
  "finished_at": null
}
```
Errors: 403, 409 (a run is already in progress), 422 (all topics blank).

### `GET /api/v1/news/refresh/status`
The latest run, in the same shape as above. Poll this every few seconds after a refresh until `status` is no longer `running`.

`status` is one of:
- `succeeded`
- `partial`: some providers failed or Ollama was unavailable. The articles were still stored.
- `failed`: nothing was collected.

```json
{
  "id": 17,
  "trigger": "manual",
  "status": "partial",
  "topics": ["Python", "React"],
  "stats": {
    "fetched": 61, "unique": 54, "inserted": 31, "updated": 23,
    "per_topic": { "Python": 33, "React": 28 },
    "ai_requested": 31, "ai_summarized": 31, "ai_status": "ok"
  },
  "errors": [ { "topic": "Python", "source": "reddit", "message": "HTTP 403" } ],
  "started_at": "2026-12-09T10:20:00Z",
  "finished_at": "2026-12-09T10:22:13Z"
}
```
Errors: 404 `No collection runs yet`.

---

## Daily collection (Render)

Collection runs in a separate process, `python -m app.workers.collect_news`. The API process never schedules anything itself.

Set it up as a **Render Cron Job** using the same Docker image:
- Schedule: `0 6 * * *` (06:00 UTC)
- Command: `python -m app.workers.collect_news`
- Env vars: the same as the web service, especially `DATABASE_URL` and the `NEWS_*` and `OLLAMA_*` variables

How a run behaves:
- If a scheduled run already succeeded today (UTC), the job exits 0 without collecting. Use `--force` to run anyway.
- Only one run can be active at a time, enforced by a unique partial index. If a run is already active, the job exits 2.
- Articles are deduplicated by normalized URL and by `(source, external_id)`, both enforced by unique constraints. Re-running never creates duplicates.
- Exit codes: 0 means ok, partial or skipped; 1 means failed; 2 means another run was already active.

**Ollama on Render:** a Render service can't reach an Ollama running on your laptop. Either:
1. set `OLLAMA_ENABLED=false` on Render (articles get rule-based categories and no summaries), then run the backfill locally against the same database:
   `poetry run python -m app.workers.collect_news --backfill-summaries 200`
2. or point `OLLAMA_BASE_URL` at an Ollama host that Render can reach.

Other options: `--no-summarize`, `--topics "Rust,Go"`.
