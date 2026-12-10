from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_email
from app.core.config import settings
from app.db.session import get_db
from app.features.push import service
from app.features.push.schemas import Preferences, PublicKey, SubscriptionDelete, SubscriptionIn, TestResult
from app.integrations.push import webpush_client

pushRouter = APIRouter(tags=["Push notifications"])


@pushRouter.get("/push/public-key", response_model=PublicKey)
def public_key(current_user: str = Depends(get_current_email)) -> PublicKey:
    if not webpush_client.is_configured():
        raise HTTPException(status_code=503, detail="Push notifications are not configured on the server")
    return PublicKey(public_key=settings.VAPID_PUBLIC_KEY)


@pushRouter.post("/push/subscriptions", status_code=status.HTTP_201_CREATED)
def subscribe(
    payload: SubscriptionIn,
    response: Response,
    user_agent: str | None = Header(default=None),
    current_user: str = Depends(get_current_email),
    db: Session = Depends(get_db),
) -> dict:
    """Idempotent: 201 when new, 200 when this browser was already subscribed."""

    created = service.upsert_subscription(
        db, current_user, payload.endpoint, payload.keys.p256dh, payload.keys.auth, (user_agent or "")[:500] or None
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return {"subscribed": True}


@pushRouter.delete("/push/subscriptions", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(
    payload: SubscriptionDelete,
    current_user: str = Depends(get_current_email),
    db: Session = Depends(get_db),
) -> Response:
    service.delete_subscription(db, current_user, payload.endpoint)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@pushRouter.post("/push/test", response_model=TestResult)
async def send_test(current_user: str = Depends(get_current_email), db: Session = Depends(get_db)) -> TestResult:
    if not webpush_client.is_configured():
        raise HTTPException(status_code=503, detail="Push notifications are not configured on the server")
    result = await service.send_to_user(
        db,
        current_user,
        {
            "title": "Mandy notifications are on",
            "body": "You'll hear about interviews, assessments and offers here.",
            "url": "/mail",
            "tag": "mandy-test",
            "category": "test",
        },
    )
    return TestResult(sent=result.sent, failed=result.failed)


@pushRouter.get("/notifications/preferences", response_model=Preferences)
def get_preferences(current_user: str = Depends(get_current_email), db: Session = Depends(get_db)) -> Preferences:
    preference = service.get_preferences(db, current_user)
    return Preferences(enabled=preference.enabled, categories=preference.categories)


@pushRouter.put("/notifications/preferences", response_model=Preferences)
def put_preferences(
    payload: Preferences, current_user: str = Depends(get_current_email), db: Session = Depends(get_db)
) -> Preferences:
    preference = service.save_preferences(db, current_user, payload.enabled, [str(c) for c in payload.categories])
    return Preferences(enabled=preference.enabled, categories=preference.categories)
