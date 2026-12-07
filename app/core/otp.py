import hashlib
import hmac
import secrets

from app.core.config import settings

def generate_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"

def hash_otp(otp: str) -> str:
    if not settings.OTP_HASH_SECRET:
        raise RuntimeError("OTP_HASH_SECRET is not configured")

    return hmac.new(
        settings.OTP_HASH_SECRET.encode("utf-8"),
        otp.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def verify_otp_hash(otp: str, stored_hash: str) -> bool:
    return hmac.compare_digest(
        hash_otp(otp),
        stored_hash
    )