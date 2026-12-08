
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