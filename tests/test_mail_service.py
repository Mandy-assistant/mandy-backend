from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.features.email.models import GmailConnection
from app.features.email.service import save_gmail_connection
from app.features.mail import repository, service
from app.features.mail.constants import MailCategory
from app.features.mail.models import JobEmail
from app.features.push import service as push_service
from app.features.push.models import PushSubscription
from app.integrations.ai.mail_classifier import MailClassification
from app.integrations.ai.ollama_client import OllamaResponseError, OllamaUnavailableError
from app.integrations.email.gmail_client import GmailAuthError, GmailHistoryExpiredError, GmailMessage
from app.integrations.push import webpush_client
from tests.conftest import ADMIN

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


def message(mid: str, subject: str, sender: str = "jobs-noreply@linkedin.com", labels=("INBOX",)) -> GmailMessage:
    return GmailMessage(id=mid, thread_id=f"t{mid}", label_ids=list(labels), from_name="Sender", from_email=sender,
                        subject=subject, snippet=f"snippet {mid}", received_at=NOW, body="body")


class FakeReader:
    def __init__(self, messages: list[GmailMessage], history: list[str] | None = None, expired=False, auth_error=False):
        self.messages = {m.id: m for m in messages}
        self.history = history
        self.expired = expired
        self.auth_error = auth_error
        self.calls: list[str] = []

    def current_history_id(self) -> str:
        return "500"

    def list_recent(self, query: str, limit: int) -> list[str]:
        self.calls.append(f"recent:{query}")
        if self.auth_error:
            raise GmailAuthError("invalid_grant")
        return list(self.messages)

    def list_added_since(self, history_id: str, limit: int):
        self.calls.append(f"history:{history_id}")
        if self.auth_error:
            raise GmailAuthError("invalid_grant")
        if self.expired:
            raise GmailHistoryExpiredError(history_id)
        return list(self.history if self.history is not None else self.messages), "600"

    def get_messages(self, ids: list[str]) -> list[GmailMessage]:
        self.calls.append(f"get:{','.join(ids)}")
        return [self.messages[i] for i in ids if i in self.messages]


def by_subject(rules: dict[str, MailClassification]):
    seen = []

    async def classifier(mail):
        seen.append(mail.subject)
        for needle, result in rules.items():
            if needle in mail.subject:
                return result
        return MailClassification(category=None)

    classifier.seen = seen
    return classifier


@pytest.fixture(autouse=True)
def mail_settings(monkeypatch):
    monkeypatch.setattr(settings, "GMAIL_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "MAIL_BACKFILL_DAYS", 14)


@pytest.fixture
def connection(db) -> GmailConnection:
    return save_gmail_connection(db, ADMIN, "refresh-token")


@pytest.fixture
def pushes(monkeypatch, db):
    sent = []

    def fake_send(endpoint, p256dh, auth, payload, urgency="normal"):
        sent.append((endpoint, payload, urgency))
        return "gone" if endpoint.endswith("/dead") else "ok"

    monkeypatch.setattr(webpush_client, "send", fake_send)
    db.add(PushSubscription(user_email=ADMIN, endpoint="https://push.test/phone", p256dh="k", auth="a"))
    db.add(PushSubscription(user_email=ADMIN, endpoint="https://push.test/dead", p256dh="k", auth="a"))
    db.commit()
    return sent


INBOX = [
    message("1", "Interview invitation: Frontend Developer at Acme", sender="hiring@acme.dev"),
    message("2", "Mathan, your application was sent to Okta"),
    message("3", "Your HDFC account statement", sender="alerts@hdfcbank.in"),  # dropped by the pre-filter
    message("4", "Join our coding challenge: $3,000 in prizes", sender="yo@dev.to"),
    message("5", "Interview prep spam", sender="x@spam.test", labels=("SPAM",)),
]

AI = by_subject({
    "Interview invitation": MailClassification(category=MailCategory.INTERVIEW, company="Acme", role="Frontend Developer",
                                               summary="Acme invited you to interview.", action_needed=True),
    # The model mislabels the confirmation as an alert: the service corrects it.
    "application was sent": MailClassification(category=MailCategory.JOB_ALERT, company="Okta"),
    # A job alert from a non job platform is dropped.
    "coding challenge": MailClassification(category=MailCategory.JOB_ALERT),
})


async def test_backfill_stores_job_mail_and_never_pushes(db, connection, pushes):
    reader = FakeReader(INBOX)
    stats = await service.sync_connection(db, connection, reader_factory=lambda token: reader, classifier=AI)

    assert stats.status == "succeeded" and stats.mode == "backfill"
    assert reader.calls[0] == "recent:newer_than:14d"
    assert "Your HDFC account statement" not in AI.seen  # pre-filter: never sent to Ollama
    rows = {r.gmail_message_id: r for r in db.query(JobEmail).all()}
    assert set(rows) == {"1", "2"}
    assert rows["1"].category == "interview" and rows["1"].category_source == "ai" and rows["1"].action_needed
    assert rows["2"].category == "application_received"
    assert stats.notified == 0 and pushes == []

    db.refresh(connection)
    assert connection.history_id == "500" and connection.last_synced_at and connection.sync_started_at is None


async def test_incremental_pushes_preferred_categories_once(db, connection, pushes):
    connection.history_id = "400"
    db.commit()
    reader = FakeReader(INBOX)
    stats = await service.sync_connection(db, connection, reader_factory=lambda token: reader, classifier=AI)

    assert stats.mode == "incremental" and reader.calls[0] == "history:400"
    # Only the interview is in the default notify categories; application_received is not.
    assert stats.notified == 1
    _endpoint, payload, urgency = pushes[0]
    assert payload["title"] == "Interview · Acme" and payload["url"].startswith("/mail?id=") and urgency == "high"
    # The dead subscription was removed.
    assert [s.endpoint for s in db.query(PushSubscription).all()] == ["https://push.test/phone"]
    db.refresh(connection)
    assert connection.history_id == "600"

    # A second run sees the same ids: nothing stored or pushed twice.
    pushes.clear()
    connection.last_synced_at = None
    db.commit()
    again = await service.sync_connection(db, connection, reader_factory=lambda token: reader, classifier=AI)
    assert again.stored == 0 and pushes == []
    assert db.query(JobEmail).count() == 2


async def test_push_respects_preferences(db, connection, pushes):
    push_service.save_preferences(db, ADMIN, enabled=False, categories=["interview"])
    connection.history_id = "400"
    db.commit()
    stats = await service.sync_connection(db, connection, reader_factory=lambda token: FakeReader(INBOX), classifier=AI)
    assert stats.stored == 2 and stats.notified == 0 and pushes == []


async def test_expired_history_falls_back_to_backfill(db, connection):
    connection.history_id = "1"
    db.commit()
    reader = FakeReader(INBOX, expired=True)
    stats = await service.sync_connection(db, connection, reader_factory=lambda token: reader, classifier=AI)
    assert stats.mode == "backfill" and stats.stored == 2


async def test_ollama_down_uses_rules_for_the_rest_of_the_run(db, connection):
    calls = []

    async def down(mail):
        calls.append(mail.subject)
        raise OllamaUnavailableError("down")

    stats = await service.sync_connection(db, connection, reader_factory=lambda token: FakeReader(INBOX), classifier=down)
    assert len(calls) == 1  # gave up on Ollama after the first failure
    assert stats.rules == stats.candidates and stats.ai == 0
    rows = {r.gmail_message_id: r for r in db.query(JobEmail).all()}
    assert rows["1"].category == "interview" and rows["1"].category_source == "rules"
    assert rows["2"].category == "application_received"
    assert "4" not in rows


async def test_bad_ollama_answer_falls_back_for_that_message(db, connection):
    async def flaky(mail):
        if "Interview" in mail.subject:
            raise OllamaResponseError("bad json")
        return MailClassification(category=None)

    stats = await service.sync_connection(db, connection, reader_factory=lambda token: FakeReader(INBOX), classifier=flaky)
    assert stats.rules == 1 and stats.ai == stats.candidates - 1
    assert [r.gmail_message_id for r in db.query(JobEmail).all()] == ["1"]


async def test_auth_error_marks_reauth_required(db, connection):
    stats = await service.sync_connection(
        db, connection, reader_factory=lambda token: FakeReader([], auth_error=True), classifier=AI
    )
    assert stats.status == "reauth_required"
    db.refresh(connection)
    assert connection.status == "reauth_required" and "Reconnect" in connection.last_error
    assert connection.sync_started_at is None
    assert repository.active_connections(db) == []


async def test_unexpected_error_is_recorded_and_released(db, connection):
    def broken(token):
        raise RuntimeError("boom")

    stats = await service.sync_connection(db, connection, reader_factory=broken, classifier=AI)
    assert stats.status == "failed" and stats.error == "Sync failed: RuntimeError"
    db.refresh(connection)
    assert connection.sync_started_at is None and connection.last_error == "Sync failed: RuntimeError"


async def test_concurrent_run_is_skipped(db, connection):
    connection.sync_started_at = datetime.now(UTC)
    db.commit()
    stats = await service.sync_connection(db, connection, reader_factory=lambda token: FakeReader(INBOX), classifier=AI)
    assert stats.status == "skipped" and db.query(JobEmail).count() == 0

    # A stale marker (crashed run) is taken over.
    connection.sync_started_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()
    stats = await service.sync_connection(db, connection, reader_factory=lambda token: FakeReader(INBOX), classifier=AI)
    assert stats.status == "succeeded"


@pytest.mark.parametrize("subject, snippet, sender, ai, expected", [
    ("Notification of receipt - Frontend Developer", "Thank you very much for your application",
     "do-not-reply@successfactors.com", MailClassification(category=MailCategory.RECRUITER_OUTREACH, role="Frontend Developer"),
     MailCategory.APPLICATION_RECEIVED),
    ("RAG, Agents & Agentic AI: Unlock the modern AI stack", "Live masterclass", "hello@scaler.com",
     MailClassification(category=MailCategory.RECRUITER_OUTREACH), None),
    ("Frontend role at Acme", "I came across your profile", "jane@acme.dev",
     MailClassification(category=MailCategory.RECRUITER_OUTREACH, role="Frontend Engineer"), MailCategory.RECRUITER_OUTREACH),
    ("Nest Digital Update", "Thank you for your recent application to NeST Digital for the position", "jobs@nestgroup.net",
     MailClassification(category=MailCategory.RECRUITER_OUTREACH, role="Software Engineer"), MailCategory.APPLICATION_RECEIVED),
    ("Interview on Monday", "", "hiring@acme.dev", MailClassification(category=MailCategory.INTERVIEW), MailCategory.INTERVIEW),
])
def test_corrections(subject, snippet, sender, ai, expected):
    msg = message("9", subject, sender=sender)
    msg.snippet = snippet
    assert service._correct(msg, ai).category == expected
