
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from app.core.config import settings
from app.features.email.models import GmailConnection


def get_fernet() -> Fernet:
    """
    Returns the Fernet encryption instance.
    """

    key = settings.GMAIL_TOKEN_ENCRYPTION_KEY

    if not key:
        raise RuntimeError(
            "GMAIL_TOKEN_ENCRYPTION_KEY is not configured"
        )

    return Fernet(key.encode())


def encrypt_refresh_token(refresh_token: str) -> str:
    """
    Encrypts the Gmail refresh token.
    """

    encrypted_token = get_fernet().encrypt(
        refresh_token.encode()
    )

    return encrypted_token.decode()


def decrypt_refresh_token(encrypted_token: str) -> str:
    """
    Decrypts the Gmail refresh token.
    """

    decrypted_token = get_fernet().decrypt(
        encrypted_token.encode()
    )

    return decrypted_token.decode()


def save_gmail_connection(
    db: Session,
    email: str,
    refresh_token: str,
) -> GmailConnection:
    """
    Saves or updates a Gmail connection.
    """

    encrypted_token = encrypt_refresh_token(refresh_token)

    connection = (
        db.query(GmailConnection)
        .filter(GmailConnection.email == email)
        .first()
    )

    if connection:
        connection.refresh_token = encrypted_token
    else:
        connection = GmailConnection(
            email=email,
            refresh_token=encrypted_token,
        )
        db.add(connection)

    db.commit()
    db.refresh(connection)

    return connection


def get_gmail_refresh_token(
    db: Session,
    email: str,
) -> str | None:
    """
    Retrieves and decrypts a saved Gmail refresh token.
    """

    connection = (
        db.query(GmailConnection)
        .filter(GmailConnection.email == email)
        .first()
    )

    if not connection:
        return None

    return decrypt_refresh_token(connection.refresh_token)
