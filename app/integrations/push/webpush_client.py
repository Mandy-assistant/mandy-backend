"""Web Push (VAPID) sender. Synchronous: call it with asyncio.to_thread from async code."""

import json
import logging
from typing import Literal

from pywebpush import WebPushException, webpush

from app.core.config import settings

logger = logging.getLogger(__name__)

SendResult = Literal["ok", "gone", "error"]


def is_configured() -> bool:
    # pywebpush only accepts a mailto: contact for the VAPID "sub" claim.
    return bool(
        settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY and settings.VAPID_SUBJECT.startswith("mailto:")
    )


def send(endpoint: str, p256dh: str, auth: str, payload: dict, urgency: str = "normal") -> SendResult:
    """Send one push. "gone" means the subscription is dead (404/410) and should be deleted."""

    if not is_configured():
        logger.warning("Push skipped: VAPID keys are not configured")
        return "error"

    try:
        webpush(
            subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=24 * 60 * 60,
            headers={"Urgency": urgency},
            timeout=10,
        )
        return "ok"
    except WebPushException as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status in (404, 410):
            return "gone"
        logger.warning("Push failed: HTTP %s", status)
        return "error"
    except Exception:  # network errors, bad keys
        logger.exception("Push failed")
        return "error"
