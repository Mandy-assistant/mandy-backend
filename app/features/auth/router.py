from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.features.auth.service import (
    send_otp as send_otp_service,
    verify_otp as verify_otp_service,
)
from app.features.auth.schemas import (
    SendOTPResponse,
    VerifyOTPRequest,
    VerifyOTPResponse,
)

authRouter = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)


@authRouter.post("/send-otp", response_model=SendOTPResponse)
async def send_otp_endpoint(
    db: Session = Depends(get_db)
) -> SendOTPResponse:
    return await send_otp_service(db)


@authRouter.post("/verify-otp", response_model=VerifyOTPResponse)
def verify_otp_endpoint(
    payload: VerifyOTPRequest,
    response: Response,
    db: Session = Depends(get_db)
) -> VerifyOTPResponse:
    return verify_otp_service(db, payload.otp, response)