import logging

from app.features.auth.models import OTP
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.otp import generate_otp, hash_otp, verify_otp_hash
from app.integrations.email.resend_client import send_email
from app.core.config import settings
from datetime import datetime, timedelta, timezone
from app.features.auth.schemas import SendOTPResponse, VerifyOTPResponse
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


async def send_otp(db: Session) -> SendOTPResponse:
    generated_otp = generate_otp()

    try:
        otp = OTP(
            otp_hash=hash_otp(generated_otp), expires_at=datetime.now(timezone.utc) + timedelta(minutes=5)
        )

        db.add(otp)
        db.commit()
        db.refresh(otp)

        await send_email(
            subject="Your Mandy Assistant OTP",
            html=f"""
                <h2>Mandy Assistant Login</h2>
                <p>Your OTP code is:</p>
                <h1>{generated_otp}</h1>
                <p>This OTP expires in 5 minutes.</p>
            """,
        )

        return {"message": "OTP sent successfully"}

    except Exception:
        logger.exception("OTP sending failed")
        raise HTTPException(
            status_code=502, detail="Unable to send OTP email. Please try again."
        )


def verify_otp(db: Session, otp_code: str) -> VerifyOTPResponse:
    try:
        otp_record = (
            db.query(OTP)
            .filter(OTP.is_used.is_(False))
            .order_by(OTP.created_at.desc())
            .first()
        )

        if not otp_record:
            raise HTTPException(status_code=404, detail="OTP not found")

        if datetime.now(timezone.utc) > otp_record.expires_at:
            raise HTTPException(status_code=400, detail="OTP has expired")

        if not verify_otp_hash(otp_code, otp_record.otp_hash):
            raise HTTPException(status_code=400, detail="Invalid OTP")

        otp_record.is_used = True
        db.commit()

        return VerifyOTPResponse(message="OTP verified successfully")

    except HTTPException:
        raise

    except SQLAlchemyError:
        db.rollback()
        logger.exception("Database error during OTP verification")
        raise HTTPException(status_code=500, detail="Unable to verify OTP")

    except Exception:
        db.rollback()
        logger.exception("Unexpected error during OTP verification")
        raise HTTPException(status_code=500, detail="An unexpected error occurred")
