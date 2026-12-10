# Job mail (Gmail) and push notifications

Mandy reads the connected Gmail account (read-only), keeps only job-search email,
sorts it into categories with local Ollama, and sends Web Push notifications for the
important ones.

## Pipeline

```
Gmail (history since last checkpoint, or last MAIL_BACKFILL_DAYS on first sync)
  → skip SPAM / TRASH / DRAFT / SENT / CHAT, and ids already stored
  → rules.could_be_job_related   (cheap pre-filter: job-board/ATS senders, job keywords;
                                  LinkedIn social noise dropped)
  → Ollama mail_classifier       (one email per request: category or not_job_related,
                                  company, role, one-line summary, action_needed)
      └ Ollama down → rules.classify for the rest of the run; bad answer → rules for that email
  → service._correct             (fixes the small model's known mistakes, see below)
  → job_emails                   (metadata + Gmail snippet + AI fields; never the full body)
  → Web Push                     (incremental syncs only; categories from notification_preferences)
```

Corrections applied after Ollama, all checked against a real inbox:
- "Your application was sent to X", "Thank you for your (recent) application", "You applied for N jobs",
  "Notification of receipt" → `application_received` (the model often says job_alert / recruiter_outreach).
- `job_alert` from a sender that is not a job board / ATS / LinkedIn → dropped (contests, newsletters).
- `recruiter_outreach` without a named role → dropped (masterclass ads, careers-site account emails).

Categories: `interview`, `assessment`, `offer`, `application_update`, `application_received`,
`rejection`, `recruiter_outreach`, `job_alert`. Pushes by default for interview, assessment,
offer, application_update and rejection.

## Running the sync

The API never schedules jobs. Run the worker from a cron every 2–5 minutes:

```bash
python -m app.workers.sync_gmail              # incremental pass over every active connection
python -m app.workers.sync_gmail --backfill   # re-scan the last MAIL_BACKFILL_DAYS (never pushes)
python -m app.workers.sync_gmail --watch 120  # local development: loop every 120 s
```

Overlapping runs (cron + "Check now" in the app) are safe: `gmail_connections.sync_started_at`
works as a lock, and a marker older than `MAIL_SYNC_STALE_MINUTES` is treated as a crashed run.
If Google rejects the refresh token, the connection becomes `reauth_required` and the app asks the
user to reconnect. Connecting again clears it and starts a backfill.

Ollama must be reachable from wherever the worker runs; otherwise emails are sorted by the
keyword rules (`category_source = "rules"`).

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `FRONTEND_URL` | `http://localhost:3001` | Where the OAuth callback sends the browser (`/mail?gmail=…`) |
| `MAIL_BACKFILL_DAYS` | `14` | Look-back for the first sync |
| `MAIL_SYNC_MAX_MESSAGES` | `300` | Messages fetched per sync at most |
| `MAIL_SYNC_STALE_MINUTES` | `15` | When a sync lock counts as crashed |
| `MAIL_SYNC_COOLDOWN_SECONDS` | `30` | Minimum gap between manual syncs |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` | – | `poetry run python scripts/generate_vapid_keys.py` |
| `VAPID_SUBJECT` | – | Contact for push services; must be `mailto:…` |

Changing the VAPID keys invalidates every browser subscription (users turn notifications on again).

## API (all under `/api/v1`, cookie auth)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/connect` | Starts Google OAuth (full-page navigation) |
| GET | `/callback` | Google returns here → 302 to `{FRONTEND_URL}/mail?gmail=connected` or `?gmail=error&reason=denied\|invalid_state\|wrong_account\|no_refresh_token\|failed` |
| GET | `/mail/status` | `{connected, email, status, last_synced_at, last_error, syncing}` |
| POST | `/mail/sync` | 202; 404 not connected; 409 running or reauth needed; 429 cooldown |
| GET | `/mail` | `?page&limit&category(repeat)&unread=true` → `{items, page, limit, total, total_pages, unread_count}` |
| GET | `/mail/summary` | `{unread_count, by_category}` |
| GET | `/mail/categories` | `[{id, label}]` in display order |
| GET / PATCH | `/mail/{id}` | PATCH body `{is_read}` (Mandy only; Gmail is never changed) |
| POST | `/mail/read-all` | 204 |
| GET | `/push/public-key` | 503 when VAPID isn't configured |
| POST / DELETE | `/push/subscriptions` | Body: `PushSubscription.toJSON()` / `{endpoint}` |
| POST | `/push/test` | `{sent, failed}` |
| GET / PUT | `/notifications/preferences` | `{enabled, categories}` |

Push payload (rendered by the frontend service worker):
`{"title": "Interview · Acme", "body": "<AI summary or subject>", "url": "/mail?id=<id>", "tag": "job-email-<id>", "category": "interview"}`.
Dead subscriptions (404/410 from the push service) are deleted automatically.
