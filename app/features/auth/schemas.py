from pydantic import BaseModel, Field


class VerifyOTPRequest(BaseModel):
    otp: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$"
    )

class VerifyOTPResponse(BaseModel):
    message: str

class SendOTPResponse(BaseModel):
    message: str