import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, inspect

from app.core.config import settings
from app.features.email import router as email_router
from app.features.email.models import GmailConnection
from app.features.email.service import save_gmail_connection
from app.features.mail import service as mail_service
from app.features.mail.models import JobEmail
from app.features.mail.router import get_mail_session_factory
from app.features.push.models import PushSubscription
from app.integrations.push import webpush_client
from app.main import app
from tests.conftest import ADMIN, OTHER_USER, login

BASE = "/api/v1/mail"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def mail_settings(monkeypatch, session_factory):
    monkeypatch.setattr(settings, "GMAIL_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://app.test")
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", "public-key")
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", "private-key")
    monkeypatch.setattr(settings, "VAPID_SUBJECT", "mailto:push@example.com")
    app.dependency_overrides[get_mail_session_factory] = lambda: session_factory


@pytest.fixture
def background_syncs(monkeypatch):
    started = []

    async def fake(session_factory, user_email, force_backfill=False):
        started.append(user_email)

    monkeypatch.setattr(mail_service, "sync_in_background", fake)
    return started


def email(i: int, category: str, user: str = ADMIN, read: bool = False, hours: int = 0) -> JobEmail:
    return JobEmail(user_email=user, gmail_message_id=f"m{i}", thread_id=f"t{i}", from_name="HR", from_email="hr@acme.dev",
                    subject=f"Subject {i}", snippet="snippet", received_at=NOW - timedelta(hours=hours), category=category,
                    category_source="ai", company="Acme", role="Engineer", summary="Summary", is_read=read)


@pytest.fixture
def seeded(db):
    rows = [email(1, "interview", hours=1), email(2, "job_alert", hours=2, read=True), email(3, "offer", hours=0),
            email(4, "interview", user=OTHER_USER)]
    db.add_all(rows)
    db.commit()
    return {r.gmail_message_id: r.id for r in rows}


@pytest.mark.parametrize("method, path", [
    ("get", BASE), ("get", f"{BASE}/status"), ("post", f"{BASE}/sync"), ("get", f"{BASE}/summary"),
    ("get", f"{BASE}/categories"), ("get", f"{BASE}/1"), ("patch", f"{BASE}/1"), ("post", f"{BASE}/read-all"),
    ("get", "/api/v1/push/public-key"), ("post", "/api/v1/push/subscriptions"), ("delete", "/api/v1/push/subscriptions"),
    ("post", "/api/v1/push/test"), ("get", "/api/v1/notifications/preferences"), ("put", "/api/v1/notifications/preferences"),
])
def test_requires_auth(client, method, path):
    assert client.request(method, path).status_code == 401


def test_list_filters_and_isolation(client, seeded):
    login(client)
    body = client.get(BASE).json()
    assert [i["gmail_message_id"] for i in body["items"]] == ["m3", "m1", "m2"]  # newest first, own rows only
    assert body["total"] == 3 and body["unread_count"] == 2 and body["total_pages"] == 1
    item = body["items"][0]
    assert item["gmail_url"] == "https://mail.google.com/mail/u/0/#all/t3" and item["category"] == "offer"

    assert client.get(f"{BASE}?category=interview&category=offer").json()["total"] == 2
    assert client.get(f"{BASE}?unread=true").json()["total"] == 2
    assert client.get(f"{BASE}?category=bogus").status_code == 422
    paged = client.get(f"{BASE}?limit=2&page=2").json()
    assert paged["total_pages"] == 2 and len(paged["items"]) == 1


def test_get_patch_read_all_summary(client, seeded):
    login(client)
    other = seeded["m4"]
    assert client.get(f"{BASE}/{other}").status_code == 404
    assert client.patch(f"{BASE}/{other}", json={"is_read": True}).status_code == 404

    mid = seeded["m1"]
    assert client.patch(f"{BASE}/{mid}", json={"is_read": True}).json()["is_read"] is True
    assert client.get(f"{BASE}/summary").json() == {"unread_count": 1, "by_category": {"interview": 1, "job_alert": 1, "offer": 1}}
    assert client.post(f"{BASE}/read-all").status_code == 204
    assert client.get(f"{BASE}/summary").json()["unread_count"] == 0

    categories = client.get(f"{BASE}/categories").json()
    assert categories[0] == {"id": "interview", "label": "Interview"} and len(categories) == 8


def test_status_and_sync_rules(client, db, background_syncs):
    login(client)
    assert client.get(f"{BASE}/status").json()["connected"] is False
    assert client.post(f"{BASE}/sync").status_code == 404

    connection = save_gmail_connection(db, ADMIN, "token")
    status = client.get(f"{BASE}/status").json()
    assert status["connected"] is True and status["status"] == "active" and status["syncing"] is False

    assert client.post(f"{BASE}/sync").status_code == 202
    assert background_syncs == [ADMIN]

    connection.last_synced_at = datetime.now(UTC)
    db.commit()
    assert client.post(f"{BASE}/sync").status_code == 429

    connection.sync_started_at = datetime.now(UTC)
    db.commit()
    assert client.post(f"{BASE}/sync").status_code == 409
    assert client.get(f"{BASE}/status").json()["syncing"] is True

    connection.sync_started_at = None
    connection.status = "reauth_required"
    db.commit()
    assert client.post(f"{BASE}/sync").status_code == 409


# --- Push ---------------------------------------------------------------------------

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "key", "auth": "secret"}}


def test_push_subscribe_unsubscribe(client, db):
    login(client)
    assert client.get("/api/v1/push/public-key").json() == {"public_key": "public-key"}
    assert client.post("/api/v1/push/subscriptions", json=SUB).status_code == 201
    assert client.post("/api/v1/push/subscriptions", json=SUB).status_code == 200
    assert db.query(PushSubscription).count() == 1
    bad = {**SUB, "endpoint": "http://insecure.test"}
    assert client.post("/api/v1/push/subscriptions", json=bad).status_code == 422
    # Another user can't delete it.
    login(client, OTHER_USER)
    client.request("DELETE", "/api/v1/push/subscriptions", json={"endpoint": SUB["endpoint"]})
    assert db.query(PushSubscription).count() == 1
    login(client)
    assert client.request("DELETE", "/api/v1/push/subscriptions", json={"endpoint": SUB["endpoint"]}).status_code == 204
    assert db.query(PushSubscription).count() == 0


def test_push_test_and_not_configured(client, monkeypatch):
    login(client)
    client.post("/api/v1/push/subscriptions", json=SUB)
    monkeypatch.setattr(webpush_client, "send", lambda *a, **k: "ok")
    assert client.post("/api/v1/push/test").json() == {"sent": 1, "failed": 0}

    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", "")
    assert client.get("/api/v1/push/public-key").status_code == 503
    assert client.post("/api/v1/push/test").status_code == 503


def test_preferences(client):
    login(client)
    defaults = client.get("/api/v1/notifications/preferences").json()
    assert defaults["enabled"] is True and "interview" in defaults["categories"] and "job_alert" not in defaults["categories"]
    saved = client.put("/api/v1/notifications/preferences",
                       json={"enabled": False, "categories": ["job_alert", "interview", "interview"]}).json()
    assert saved == {"enabled": False, "categories": ["interview", "job_alert"]}
    assert client.put("/api/v1/notifications/preferences", json={"enabled": True, "categories": ["nope"]}).status_code == 422


# --- OAuth callback -------------------------------------------------------------------


@pytest.fixture
def oauth(monkeypatch):
    account = {"email": ADMIN, "refresh_token": "new-refresh"}
    monkeypatch.setattr(email_router, "exchange_authorization_code",
                        lambda **kw: SimpleNamespace(refresh_token=account["refresh_token"]))
    monkeypatch.setattr(email_router, "get_gmail_account_email", lambda credentials: account["email"])
    return account


def callback(client, query="code=c&state=s", state_cookie="s"):
    client.cookies.set("gmail_oauth_state", state_cookie)
    client.cookies.set("gmail_code_verifier", "v")
    return client.get(f"/api/v1/callback?{query}", follow_redirects=False)


def test_callback_success_redirects_and_starts_backfill(client, db, oauth, background_syncs):
    login(client)
    response = callback(client)
    assert response.status_code == 302
    assert response.headers["location"] == "http://app.test/mail?gmail=connected"
    assert background_syncs == [ADMIN]
    connection = db.query(GmailConnection).one()
    assert connection.status == "active"


def test_callback_clears_reauth_state(client, db, oauth, background_syncs):
    connection = save_gmail_connection(db, ADMIN, "old")
    connection.status, connection.last_error = "reauth_required", "expired"
    db.commit()
    login(client)
    callback(client)
    db.refresh(connection)
    assert connection.status == "active" and connection.last_error is None


@pytest.mark.parametrize("setup, reason", [
    (lambda acc: None, "denied"),
    (lambda acc: None, "invalid_state"),
    (lambda acc: acc.update(email="someone-else@example.com"), "wrong_account"),
    (lambda acc: acc.update(refresh_token=None), "no_refresh_token"),
])
def test_callback_errors_redirect_with_reason(client, oauth, background_syncs, setup, reason):
    login(client)
    setup(oauth)
    if reason == "denied":
        response = callback(client, query="error=access_denied")
    elif reason == "invalid_state":
        response = callback(client, state_cookie="other")
    else:
        response = callback(client)
    assert response.status_code == 302
    assert response.headers["location"] == f"http://app.test/mail?gmail=error&reason={reason}"
    assert background_syncs == []


def test_callback_exchange_failure(client, monkeypatch, background_syncs):
    def boom(**kw):
        raise RuntimeError("google down")

    monkeypatch.setattr(email_router, "exchange_authorization_code", boom)
    login(client)
    assert callback(client).headers["location"] == "http://app.test/mail?gmail=error&reason=failed"


# --- Migration ------------------------------------------------------------------------


def test_migration_upgrades_and_downgrades():
    path = Path(__file__).parents[1] / "alembic/versions/9d4e2f6a1b30_add_job_mail_and_push.py"
    spec = importlib.util.spec_from_file_location("mail_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "7c1e4b9a2d10"

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        # The table this migration alters, as created by the earlier gmail migration.
        connection.exec_driver_sql(
            "CREATE TABLE gmail_connections (id INTEGER PRIMARY KEY, email VARCHAR(255), refresh_token VARCHAR(2000),"
            " created_at DATETIME, updated_at DATETIME)"
        )
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
            tables = set(inspect(connection).get_table_names())
            assert {"job_emails", "push_subscriptions", "notification_preferences"} <= tables
            columns = {c["name"] for c in inspect(connection).get_columns("gmail_connections")}
            assert {"history_id", "status", "last_synced_at", "last_error", "sync_started_at"} <= columns
            migration.downgrade()
            assert "job_emails" not in set(inspect(connection).get_table_names())
