from datetime import datetime

from pydantic import BaseModel, ConfigDict, computed_field

from app.features.mail.constants import MailCategory


class JobEmailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    gmail_message_id: str
    thread_id: str
    from_name: str | None
    from_email: str
    subject: str
    snippet: str
    received_at: datetime
    category: MailCategory
    category_source: str
    company: str | None
    role: str | None
    summary: str | None
    action_needed: bool
    is_read: bool

    @computed_field
    @property
    def gmail_url(self) -> str:
        return f"https://mail.google.com/mail/u/0/#all/{self.thread_id}"


class PaginatedJobEmails(BaseModel):
    items: list[JobEmailResponse]
    page: int
    limit: int
    total: int
    total_pages: int
    unread_count: int


class JobEmailUpdate(BaseModel):
    is_read: bool


class MailSummary(BaseModel):
    unread_count: int
    by_category: dict[str, int]


class CategoryInfo(BaseModel):
    id: MailCategory
    label: str


class MailStatus(BaseModel):
    connected: bool
    email: str | None = None
    status: str | None = None
    last_synced_at: datetime | None = None
    last_error: str | None = None
    syncing: bool = False


class SyncStarted(BaseModel):
    started: bool = True
