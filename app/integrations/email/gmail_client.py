import base64
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parseaddr

from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from app.core.config import settings


GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly"
]


def create_oauth_flow(
    state: str | None = None,
    code_verifier: str | None = None,
) -> Flow:
    """
    Creates a Google OAuth flow.
    """

    if not settings.GOOGLE_CLIENT_ID:
        raise RuntimeError("GOOGLE_CLIENT_ID is not configured")

    if not settings.GOOGLE_CLIENT_SECRET:
        raise RuntimeError("GOOGLE_CLIENT_SECRET is not configured")

    if not settings.GOOGLE_REDIRECT_URI:
        raise RuntimeError("GOOGLE_REDIRECT_URI is not configured")

    client_config = {
        "web": {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.GOOGLE_REDIRECT_URI],
        }
    }

    flow = Flow.from_client_config(
        client_config,
        scopes=GMAIL_SCOPES,
        state=state,
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
        code_verifier=code_verifier,
        autogenerate_code_verifier=code_verifier is None,
    )

    return flow


def get_google_authorization_url() -> tuple[str, str, str]:
    """
    Generates Google's authorization URL, state and PKCE verifier.
    """

    flow = create_oauth_flow()

    authorization_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )

    return authorization_url, state, flow.code_verifier


def exchange_authorization_code(
    code: str,
    state: str,
    code_verifier: str,
):
    """
    Exchanges Google's authorization code for credentials.
    """

    flow = create_oauth_flow(
        state=state,
        code_verifier=code_verifier,
    )

    flow.fetch_token(code=code)

    return flow.credentials


def get_gmail_account_email(credentials) -> str:
    gmail = build(
        "gmail",
        "v1",
        credentials=credentials,
        cache_discovery=False,
    )

    profile = gmail.users().getProfile(userId="me").execute()

    return profile["emailAddress"]

# --- Reading mail (read-only) --------------------------------------------------


TOKEN_URI = "https://oauth2.googleapis.com/token"
SKIP_LABELS = {"SPAM", "TRASH", "DRAFT", "SENT", "CHAT"}

_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)
_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n\s*\n+")


class GmailAuthError(Exception):
    """The stored refresh token no longer works; the user must reconnect."""


class GmailHistoryExpiredError(Exception):
    """The saved historyId is too old for incremental sync."""


@dataclass
class GmailMessage:
    id: str
    thread_id: str
    label_ids: list[str]
    from_name: str | None
    from_email: str
    subject: str
    snippet: str
    received_at: datetime
    body: str = field(repr=False, default="")


def build_credentials(refresh_token: str) -> Credentials:
    return Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=TOKEN_URI,
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        scopes=GMAIL_SCOPES,
    )


class GmailReader:
    """Thin, synchronous wrapper over the Gmail API. Run it in a thread from async code."""

    def __init__(self, refresh_token: str):
        self._service = build("gmail", "v1", credentials=build_credentials(refresh_token), cache_discovery=False)

    def _call(self, request):
        try:
            if hasattr(request, "add"):  # BatchHttpRequest has no retries argument
                return request.execute()
            return request.execute(num_retries=2)
        except RefreshError as exc:
            raise GmailAuthError(str(exc)) from exc
        except HttpError as exc:
            if exc.resp.status == 401:
                raise GmailAuthError("Gmail rejected the credentials") from exc
            raise

    def current_history_id(self) -> str:
        return str(self._call(self._service.users().getProfile(userId="me"))["historyId"])

    def list_recent(self, query: str, limit: int) -> list[str]:
        ids: list[str] = []
        token = None
        while len(ids) < limit:
            page = self._call(
                self._service.users().messages().list(
                    userId="me", q=query, maxResults=min(100, limit - len(ids)), pageToken=token
                )
            )
            ids += [m["id"] for m in page.get("messages", [])]
            token = page.get("nextPageToken")
            if not token:
                break
        return ids

    def list_added_since(self, history_id: str, limit: int) -> tuple[list[str], str]:
        """Ids of messages added to INBOX since history_id, and the new history id."""

        ids: list[str] = []
        token = None
        latest = history_id
        while True:
            try:
                page = self._call(
                    self._service.users().history().list(
                        userId="me",
                        startHistoryId=history_id,
                        historyTypes=["messageAdded"],
                        labelId="INBOX",
                        pageToken=token,
                    )
                )
            except HttpError as exc:
                if exc.resp.status == 404:
                    raise GmailHistoryExpiredError(history_id) from exc
                raise
            latest = str(page.get("historyId", latest))
            for record in page.get("history", []):
                for added in record.get("messagesAdded", []):
                    message_id = added["message"]["id"]
                    if message_id not in ids:
                        ids.append(message_id)
            token = page.get("nextPageToken")
            if not token or len(ids) >= limit:
                break
        return ids[:limit], latest

    def get_messages(self, message_ids: list[str], chunk: int = 25) -> list[GmailMessage]:
        """Full messages, fetched with Gmail batch requests (the client is not thread-safe, so no
        parallel calls). Messages deleted since they were listed are skipped."""

        found: dict[str, GmailMessage] = {}
        errors: list[HttpError] = []

        def collect(request_id, response, exception):
            if exception is None:
                found[response["id"]] = parse_message(response)
            elif isinstance(exception, HttpError) and exception.resp.status == 404:
                return
            else:
                errors.append(exception)

        for start in range(0, len(message_ids), chunk):
            batch = self._service.new_batch_http_request(callback=collect)
            for message_id in message_ids[start : start + chunk]:
                batch.add(self._service.users().messages().get(userId="me", id=message_id, format="full"))
            self._call(batch)

        if errors:
            if any(isinstance(e, HttpError) and e.resp.status == 401 for e in errors):
                raise GmailAuthError("Gmail rejected the credentials")
            if not found:
                raise errors[0]
        return [found[i] for i in message_ids if i in found]


def parse_message(raw: dict) -> GmailMessage:
    payload = raw.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    name, address = parseaddr(headers.get("from", ""))
    internal_ms = int(raw.get("internalDate", "0"))
    return GmailMessage(
        id=raw["id"],
        thread_id=raw.get("threadId", raw["id"]),
        label_ids=raw.get("labelIds", []),
        from_name=name.strip() or None,
        from_email=address.strip().lower() or headers.get("from", "")[:255],
        subject=headers.get("subject", "").strip()[:500] or "(no subject)",
        snippet=html.unescape(raw.get("snippet", "")).strip()[:500],
        received_at=datetime.fromtimestamp(internal_ms / 1000, tz=timezone.utc),
        body=_extract_text(payload),
    )


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _extract_text(payload: dict, limit: int = 4000) -> str:
    """Plain text of a message: the text/plain part, else text/html with tags removed."""

    plain: list[str] = []
    rich: list[str] = []

    def walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            rich.append(_decode(data))
        for child in part.get("parts", []) or []:
            walk(child)

    walk(payload)
    if plain:
        text = "\n".join(plain)
    else:
        text = html.unescape(_TAG_RE.sub(" ", "\n".join(rich)))
    text = _BLANK_LINES_RE.sub("\n", _SPACE_RE.sub(" ", text)).strip()
    return text[:limit]
