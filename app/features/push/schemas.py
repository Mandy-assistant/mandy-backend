from pydantic import BaseModel, Field, field_validator

from app.features.mail.constants import MailCategory


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=255)
    auth: str = Field(min_length=1, max_length=255)


class SubscriptionIn(BaseModel):
    """The browser's PushSubscription.toJSON()."""

    endpoint: str = Field(min_length=1, max_length=2000)
    keys: SubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def https_only(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("endpoint must be an https URL")
        return value


class SubscriptionDelete(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2000)


class PublicKey(BaseModel):
    public_key: str


class TestResult(BaseModel):
    sent: int
    failed: int


class Preferences(BaseModel):
    enabled: bool
    categories: list[MailCategory]
