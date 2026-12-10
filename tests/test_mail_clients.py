import base64
import json

import pytest
from pywebpush import WebPushException
from requests import Response

from app.core.config import settings
from app.integrations.email.gmail_client import parse_message
from app.integrations.push import webpush_client


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def raw_message(parts: list[dict]) -> dict:
    return {
        "id": "m1", "threadId": "t1", "labelIds": ["INBOX", "UNREAD"], "internalDate": "1765357200000",
        "snippet": "We&#39;d like to invite you",
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [{"name": "From", "value": '"Acme Hiring" <Hiring@Acme.dev>'},
                        {"name": "Subject", "value": " Interview invitation "}],
            "parts": parts,
        },
    }


def test_parse_prefers_plain_text():
    message = parse_message(raw_message([
        {"mimeType": "text/plain", "body": {"data": b64("Hi Mathan,\n\n\nPlease book a slot.")}},
        {"mimeType": "text/html", "body": {"data": b64("<p>ignored</p>")}},
    ]))
    assert message.from_name == "Acme Hiring" and message.from_email == "hiring@acme.dev"
    assert message.subject == "Interview invitation" and message.snippet == "We'd like to invite you"
    assert message.body == "Hi Mathan,\nPlease book a slot."
    assert message.received_at.isoformat() == "2025-12-10T09:00:00+00:00"
    assert message.thread_id == "t1" and "UNREAD" in message.label_ids


def test_parse_strips_html_and_nested_parts():
    html = "<style>p{}</style><div>Hello&nbsp;<b>there</b></div><script>x()</script>"
    message = parse_message(raw_message([
        {"mimeType": "multipart/related", "parts": [{"mimeType": "text/html", "body": {"data": b64(html)}}]},
    ]))
    assert message.body == "Hello\xa0 there"


@pytest.fixture
def vapid(monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", "pub")
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", "priv")
    monkeypatch.setattr(settings, "VAPID_SUBJECT", "mailto:push@example.com")


def failing(status: int):
    def fake_webpush(**kwargs):
        response = Response()
        response.status_code = status
        raise WebPushException("push failed", response=response)

    return fake_webpush


def test_webpush_results(monkeypatch, vapid):
    captured = {}

    def ok(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(webpush_client, "webpush", ok)
    assert webpush_client.send("https://push.test/1", "k", "a", {"title": "Hi"}, urgency="high") == "ok"
    assert json.loads(captured["data"]) == {"title": "Hi"}
    assert captured["headers"] == {"Urgency": "high"} and captured["vapid_claims"] == {"sub": "mailto:push@example.com"}

    monkeypatch.setattr(webpush_client, "webpush", failing(410))
    assert webpush_client.send("https://push.test/1", "k", "a", {}) == "gone"
    monkeypatch.setattr(webpush_client, "webpush", failing(500))
    assert webpush_client.send("https://push.test/1", "k", "a", {}) == "error"


def test_webpush_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", "")
    assert webpush_client.send("https://push.test/1", "k", "a", {}) == "error"
