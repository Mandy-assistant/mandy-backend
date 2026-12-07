from app.core.http_token import decode_access_token
from fastapi import Cookie, HTTPException, status

from app.db.session import get_db
from jwt.exceptions import InvalidTokenError

__all__ = ["get_db", "get_current_user"]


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