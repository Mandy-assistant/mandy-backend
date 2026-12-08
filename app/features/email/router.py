
import secrets

from fastapi import APIRouter, Depends, Cookie, HTTPException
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


@emailRouter.get("/callback")
def gmail_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    gmail_oauth_state: str | None = Cookie(default=None),
    gmail_code_verifier: str | None = Cookie(default=None),
    current_user: str = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Handles Google's OAuth callback and saves Gmail credentials.
    """

    if error:
        raise HTTPException(
            status_code=400,
            detail="Google authorization was cancelled or denied",
        )

    if (
        not code
        or not state
        or not gmail_oauth_state
        or not gmail_code_verifier
    ):
        raise HTTPException(
            status_code=400,
            detail="Missing OAuth authorization details",
        )

    if not secrets.compare_digest(state, gmail_oauth_state):
        raise HTTPException(
            status_code=400,
            detail="Invalid OAuth state",
        )

    credentials = exchange_authorization_code(
        code=code,
        state=state,
        code_verifier=gmail_code_verifier,
    )

    gmail_email = get_gmail_account_email(credentials)

    if gmail_email.lower() != current_user.lower():
        raise HTTPException(
            status_code=403,
            detail="Please connect the Gmail account used to log in",
        )

    if settings.ADMIN_EMAIL and gmail_email.lower() != settings.ADMIN_EMAIL.lower():
        raise HTTPException(
            status_code=403,
            detail="This Gmail account is not authorized",
        )

    refresh_token = credentials.refresh_token

    if refresh_token:
        save_gmail_connection(
            db=db,
            email=gmail_email,
            refresh_token=refresh_token,
        )
    else:
        existing_token = get_gmail_refresh_token(db, gmail_email)

        if not existing_token:
            raise HTTPException(
                status_code=400,
                detail="Google did not provide a refresh token. Please reconnect with consent.",
            )

    return {
        "message": "Gmail connected successfully",
        "email": gmail_email,
    }
