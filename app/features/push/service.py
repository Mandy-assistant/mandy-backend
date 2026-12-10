"""Push subscriptions, notification preferences and fan-out to a user's devices."""

import asyncio
import logging
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.features.mail.constants import (
    CATEGORY_LABELS,
    DEFAULT_NOTIFY_CATEGORIES,
    URGENT_CATEGORIES,
    MailCategory,
)
from app.features.mail.models import JobEmail
from app.features.mail.repository import utcnow
from app.features.push.models import NotificationPreference, PushSubscription
from app.integrations.push import webpush_client

logger = logging.getLogger(__name__)


@dataclass
class FanOut:
    sent: int = 0
    failed: int = 0


# --- Subscriptions -----------------------------------------------------------------


def upsert_subscription(
    db: Session, user_email: str, endpoint: str, p256dh: str, auth: str, user_agent: str | None
) -> bool:
    """Returns True when a new subscription was created."""

    existing = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint))
    if existing:
        existing.user_email = user_email
        existing.p256dh = p256dh
        existing.auth = auth
        existing.user_agent = user_agent
        db.commit()
        return False
    db.add(PushSubscription(user_email=user_email, endpoint=endpoint, p256dh=p256dh, auth=auth, user_agent=user_agent))
    db.commit()
    return True


def delete_subscription(db: Session, user_email: str, endpoint: str) -> None:
    subscription = db.scalar(
        select(PushSubscription).where(PushSubscription.endpoint == endpoint, PushSubscription.user_email == user_email)
    )
    if subscription:
        db.delete(subscription)
        db.commit()


def subscriptions_for(db: Session, user_email: str) -> list[PushSubscription]:
    return list(db.scalars(select(PushSubscription).where(func.lower(PushSubscription.user_email) == user_email.lower())))


# --- Preferences ---------------------------------------------------------------------


def get_preferences(db: Session, user_email: str) -> NotificationPreference:
    preference = db.scalar(select(NotificationPreference).where(NotificationPreference.user_email == user_email))
    if preference is None:
        preference = NotificationPreference(
            user_email=user_email, enabled=True, categories=[str(c) for c in DEFAULT_NOTIFY_CATEGORIES]
        )
        db.add(preference)
        db.commit()
        db.refresh(preference)
    return preference


def save_preferences(db: Session, user_email: str, enabled: bool, categories: list[str]) -> NotificationPreference:
    preference = get_preferences(db, user_email)
    preference.enabled = enabled
    # Keep display order and drop duplicates.
    preference.categories = [str(c) for c in CATEGORY_LABELS if str(c) in set(categories)]
    db.commit()
    db.refresh(preference)
    return preference


# --- Sending -------------------------------------------------------------------------


async def send_to_user(db: Session, user_email: str, payload: dict, urgency: str = "normal") -> FanOut:
    """Push to every device of a user. Dead subscriptions (404/410) are deleted."""

    result = FanOut()
    for subscription in subscriptions_for(db, user_email):
        outcome = await asyncio.to_thread(
            webpush_client.send, subscription.endpoint, subscription.p256dh, subscription.auth, payload, urgency
        )
        if outcome == "ok":
            subscription.last_success_at = utcnow()
            result.sent += 1
        else:
            result.failed += 1
            if outcome == "gone":
                db.delete(subscription)
    db.commit()
    return result


def payload_for(email: JobEmail) -> dict:
    label = CATEGORY_LABELS.get(MailCategory(email.category), "Job email")
    title = f"{label} · {email.company}" if email.company else label
    body = email.summary or email.subject
    return {
        "title": title[:120],
        "body": body[:240],
        "url": f"/mail?id={email.id}",
        "tag": f"job-email-{email.id}",
        "category": email.category,
    }


async def notify_new_emails(db: Session, user_email: str, emails: list[JobEmail]) -> int:
    """Notify about new job emails the user wants pushes for. Returns how many were notified."""

    preference = get_preferences(db, user_email)
    if not preference.enabled or not emails:
        return 0
    wanted = set(preference.categories)
    notified = 0
    for email in emails:
        if email.notified_at is not None or email.category not in wanted:
            continue
        urgency = "high" if email.category in URGENT_CATEGORIES else "normal"
        outcome = await send_to_user(db, user_email, payload_for(email), urgency)
        if outcome.sent:
            email.notified_at = utcnow()
            db.commit()
            notified += 1
    return notified
