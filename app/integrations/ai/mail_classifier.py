"""Decides with local Ollama whether an email is about the user's job search.

Ollama only sees the sender, subject, Gmail snippet and a short plain-text
excerpt of one message. It never sees attachments, never produces links, and
must not invent companies or roles that are not in the text.

One message per request: small models (llama3.2:3b) are far more reliable on
a single item than on a batch.
"""

import json
import logging
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.features.mail.constants import MailCategory
from app.integrations.ai.ollama_client import OllamaResponseError, OllamaUnavailableError

logger = logging.getLogger(__name__)

NOT_JOB = "not_job_related"
_CHOICES = [c.value for c in MailCategory] + [NOT_JOB]

SYSTEM_PROMPT = f"""You sort emails for a software developer who is looking for a job.
Decide if ONE email is part of the user's own job search, and if so which kind.

Categories:
- application_received: confirms the user applied or the application was received/sent ("Thank you for applying", "your application was sent to X").
- application_update: progress on an application that is not an interview, test, offer or rejection ("next steps", "shortlisted", status changed).
- interview: invites to, schedules, reschedules or confirms an interview with a company.
- assessment: a coding test, take-home task or online assessment to complete for an application.
- offer: a job offer or offer letter.
- rejection: the company will not move forward with the user's application.
- recruiter_outreach: a recruiter or company personally contacts the user about a specific role.
- job_alert: an automated list of open jobs or a "company X is hiring" notification from a job board.
- {NOT_JOB}: anything else.

Examples:
- "Mathan, your application was sent to Acme" -> application_received (the user applied; it is NOT a job_alert).
- "You applied for 4 jobs on 09 Dec" -> application_received.
- "Acme is hiring for a Frontend role", "New jobs matching your profile", "10+ jobs for you" -> job_alert.
- "Next steps for your application" -> application_update.

These are {NOT_JOB}: course, bootcamp, certification or webinar ads (even if they mention jobs, careers or
"applications"); coding contests, hackathons and developer challenges with prizes; interview tips, interview-prep
offers or "ready to ace your interview?" marketing; premium/subscription upsells; company reviews and salary
newsletters; social notifications (likes, reactions, comments, posts, connection requests); banking, shopping,
OTP/login codes, security alerts, receipts, developer tool notifications.
recruiter_outreach is only a real person or company writing to the user about a specific open role, never a
platform's marketing.

Rules:
- Use only the given text. Never invent facts.
- company: the hiring company named in the email, else null. Not the job board (LinkedIn, Naukri, Indeed...) unless
  that board is itself the employer.
- role: the job title named in the email, else null.
- summary: one short sentence (max 20 words) saying what happened, for a notification. Empty string if {NOT_JOB}.
- action_needed: true only if the user must do something (book a slot, complete a test, reply, sign).
Return JSON only."""

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": _CHOICES},
        "company": {"type": ["string", "null"]},
        "role": {"type": ["string", "null"]},
        "summary": {"type": "string"},
        "action_needed": {"type": "boolean"},
    },
    "required": ["category", "company", "role", "summary", "action_needed"],
}

MAX_BODY_CHARS = 1500


class MailInput(BaseModel):
    from_name: str | None
    from_email: str
    subject: str
    snippet: str
    body: str = ""


class MailClassification(BaseModel):
    category: MailCategory | None  # None: not job-related
    company: str | None = None
    role: str | None = None
    summary: str | None = None
    action_needed: bool = False


class _Raw(BaseModel):
    category: str
    company: str | None = None
    role: str | None = None
    summary: str = ""
    action_needed: bool = False


def _clean(value: str | None, limit: int) -> str | None:
    if not value:
        return None
    value = value.strip().strip('"').strip()
    if not value or value.lower() in {"null", "none", "unknown", "n/a"}:
        return None
    return value[:limit]


async def classify_mail(mail: MailInput, client: httpx.AsyncClient | None = None) -> MailClassification:
    """Classify one message. Raises OllamaUnavailableError / OllamaResponseError on failure."""

    if not settings.OLLAMA_ENABLED:
        raise OllamaUnavailableError("Ollama is disabled")

    if client is None:
        async with httpx.AsyncClient(timeout=settings.OLLAMA_TIMEOUT_SECONDS) as own_client:
            return await classify_mail(mail, own_client)

    sender = f"{mail.from_name} <{mail.from_email}>" if mail.from_name else mail.from_email
    content = (
        f"From: {sender}\nSubject: {mail.subject}\nPreview: {mail.snippet}\n"
        f"Body excerpt:\n{mail.body[:MAX_BODY_CHARS]}"
    )
    request = {
        "model": settings.OLLAMA_MODEL,
        "stream": False,
        "format": RESPONSE_SCHEMA,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
    }

    try:
        response = await client.post(f"{settings.OLLAMA_BASE_URL}/api/chat", json=request)
    except httpx.TimeoutException as exc:
        raise OllamaUnavailableError("Ollama request timed out") from exc
    except httpx.HTTPError as exc:
        raise OllamaUnavailableError(f"Ollama unreachable: {type(exc).__name__}") from exc

    if response.status_code >= 400:
        raise OllamaUnavailableError(f"Ollama returned HTTP {response.status_code}")

    try:
        raw = _Raw.model_validate(json.loads(response.json()["message"]["content"]))
    except (ValueError, KeyError, TypeError, ValidationError) as exc:
        raise OllamaResponseError("Ollama returned invalid JSON") from exc

    if raw.category not in _CHOICES:
        raise OllamaResponseError(f"Unknown category {raw.category!r}")
    if raw.category == NOT_JOB:
        return MailClassification(category=None)

    return MailClassification(
        category=MailCategory(raw.category),
        company=_clean(raw.company, 255),
        role=_clean(raw.role, 255),
        summary=_clean(raw.summary, 300),
        action_needed=raw.action_needed,
    )
