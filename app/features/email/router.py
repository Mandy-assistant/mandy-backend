
import logging
import secrets
from collections.abc import Callable
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Cookie
from sqlalchemy.orm import Session
from fastapi.responses import RedirectResponse

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.db.session import get_db

from app.integrations.email.gmail_client import (
    get_google_authorization_url,
    exchange_authorization_code,
    get_gmail_account_email,
)

from app.features.email.service import (
    save_gmail_connection,
    get_gmail_refresh_token,
)
from app.features.mail import repository as mail_repository
from app.features.mail import service as mail_service
from app.features.mail.constants import CONNECTION_ACTIVE
from app.features.mail.router import get_mail_session_factory

logger = logging.getLogger(__name__)


emailRouter = APIRouter(
    prefix="",
    tags=["Gmail Integration"],
)


@emailRouter.get("/connect")
def connect_gmail(
    current_user: str = Depends(get_current_user),
):
    """
    Starts Google OAuth authorization.
    """

    authorization_url, state, code_verifier = get_google_authorization_url()

    response = RedirectResponse(url=authorization_url)

    response.set_cookie(
        key="gmail_oauth_state",
        value=state,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        max_age=600,
        path="/api/v1",
    )

    response.set_cookie(
        key="gmail_code_verifier",
        value=code_verifier,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        max_age=600,
        path="/api/v1",
    )

    return response


def _back_to_app(result: str, reason: str | None = None) -> RedirectResponse:
    """Send the browser back to the frontend's job-mail page, and drop the OAuth cookies."""

    query = {"gmail": result, **({"reason": reason} if reason else {})}
    response = RedirectResponse(url=f"{settings.FRONTEND_URL}/mail?{urlencode(query)}", status_code=302)
    for cookie in ("gmail_oauth_state", "gmail_code_verifier"):
        response.delete_cookie(cookie, path="/api/v1")
    return response


@emailRouter.get("/callback")
def gmail_callback(
    background_tasks: BackgroundTasks,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    gmail_oauth_state: str | None = Cookie(default=None),
    gmail_code_verifier: str | None = Cookie(default=None),
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
    session_factory: Callable[[], Session] = Depends(get_mail_session_factory),
):
    """
    Handles Google's OAuth callback, saves Gmail credentials, starts the first
    job-mail sync and redirects to the frontend (/mail?gmail=connected|error).
    """

    if error:
        return _back_to_app("error", "denied")

    if not code or not state or not gmail_oauth_state or not gmail_code_verifier:
        return _back_to_app("error", "invalid_state")

    if not secrets.compare_digest(state, gmail_oauth_state):
        return _back_to_app("error", "invalid_state")

    try:
        credentials = exchange_authorization_code(
            code=code,
            state=state,
            code_verifier=gmail_code_verifier,
        )
        gmail_email = get_gmail_account_email(credentials)
    except Exception:
        logger.exception("Gmail OAuth exchange failed")
        return _back_to_app("error", "failed")

    if gmail_email.lower() != current_user.lower():
        return _back_to_app("error", "wrong_account")

    if settings.ADMIN_EMAIL and gmail_email.lower() != settings.ADMIN_EMAIL.lower():
        return _back_to_app("error", "wrong_account")

    refresh_token = credentials.refresh_token

    if refresh_token:
        save_gmail_connection(
            db=db,
            email=gmail_email,
            refresh_token=refresh_token,
        )
    elif not get_gmail_refresh_token(db, gmail_email):
        return _back_to_app("error", "no_refresh_token")

    # A fresh connect clears a previous "reconnect" state, then backfills recent job mail.
    connection = mail_repository.get_connection(db, gmail_email)
    if connection is not None:
        connection.status = CONNECTION_ACTIVE
        connection.last_error = None
        db.commit()
        background_tasks.add_task(mail_service.sync_in_background, session_factory, gmail_email.lower())

    return _back_to_app("connected")
