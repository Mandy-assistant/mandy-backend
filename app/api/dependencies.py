from app.core.config import settings
from app.core.http_token import decode_access_token
from fastapi import Cookie, Depends, HTTPException, status

from app.db.session import get_db
from jwt.exceptions import InvalidTokenError

__all__ = ["get_db", "get_current_user", "require_admin"]


def get_current_user(
    access_token: str | None = Cookie(default=None)
) -> str:

    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required"
        )

    try:
        payload = decode_access_token(access_token)
        email = payload.get("sub")

        if not email:
            raise HTTPException(
                status_code=401,
                detail="Invalid authentication token"
            )

        return email

    except InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired authentication token"
        )

def require_admin(current_user: str = Depends(get_current_user)) -> str:
    """Allow only the configured ADMIN_EMAIL (fails closed if unset)."""

    if not settings.ADMIN_EMAIL or current_user.lower() != settings.ADMIN_EMAIL.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required",
        )

    return current_user


def get_current_email(current_user: str = Depends(get_current_user)) -> str:
    """The signed-in email, lowercased: the key for per-user rows (job mail, push)."""

    return current_user.strip().lower()
