import json

import httpx
import pytest

from app.core.config import settings
from app.features.mail.constants import MailCategory
from app.integrations.ai import mail_classifier
from app.integrations.ai.mail_classifier import MailInput
from app.integrations.ai.ollama_client import OllamaResponseError, OllamaUnavailableError
from tests.conftest import mock_client

pytestmark = pytest.mark.anyio

MAIL = MailInput(
    from_name="Opsio HR", from_email="interviews@opsio.in",
    subject="Next Step in Your Application: Front-End Developer Assessment",
    snippet="Please complete the assessment by Friday", body="Hi Mathan, " + "x" * 5000,
)


def reply(content: dict | str):
    body = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(200, json={"message": {"role": "assistant", "content": body}})


async def test_classify_sends_one_mail_and_parses():
    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return reply({"category": "assessment", "company": " Opsio ", "role": "Front-End Developer",
                      "summary": "Complete the front-end assessment by Friday.", "action_needed": True})

    async with mock_client(handler) as client:
        result = await mail_classifier.classify_mail(MAIL, client)

    assert captured["model"] == settings.OLLAMA_MODEL and captured["stream"] is False
    assert captured["format"]["properties"]["category"]["enum"][-1] == "not_job_related"
    user = captured["messages"][1]["content"]
    assert "interviews@opsio.in" in user and len(user) < 2000  # body is truncated
    assert result.category == MailCategory.ASSESSMENT
    assert result.company == "Opsio" and result.action_needed is True


async def test_not_job_related_and_null_strings():
    async with mock_client(lambda r: reply({"category": "not_job_related", "company": None, "role": None,
                                            "summary": "", "action_needed": False})) as client:
        assert (await mail_classifier.classify_mail(MAIL, client)).category is None

    async with mock_client(lambda r: reply({"category": "job_alert", "company": "null", "role": "Unknown",
                                            "summary": "x", "action_needed": False})) as client:
        result = await mail_classifier.classify_mail(MAIL, client)
    assert result.company is None and result.role is None


@pytest.mark.parametrize("content", ["not json", {"category": "made_up"}, {"nope": 1}])
async def test_invalid_answers(content):
    async with mock_client(lambda r: reply(content)) as client:
        with pytest.raises(OllamaResponseError):
            await mail_classifier.classify_mail(MAIL, client)


async def test_unreachable_and_disabled(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    async with mock_client(refuse) as client:
        with pytest.raises(OllamaUnavailableError):
            await mail_classifier.classify_mail(MAIL, client)

    monkeypatch.setattr(settings, "OLLAMA_ENABLED", False)
    with pytest.raises(OllamaUnavailableError):
        await mail_classifier.classify_mail(MAIL)
