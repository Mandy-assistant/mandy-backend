import os

from dotenv import load_dotenv

load_dotenv()


def _csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings:
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")
    ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")
    RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
    EMAIL_FROM = os.getenv("EMAIL_FROM", "")
    OTP_HASH_SECRET = os.getenv("OTP_HASH_SECRET", "")
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "")
    JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
    COOKIE_SECURE = os.getenv("COOKIE_SECURE", "False").lower() == "true"
    GMAIL_TOKEN_ENCRYPTION_KEY = os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY", "")
    GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "")
    # Where the Gmail OAuth callback sends the browser back to.
    FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3001").rstrip("/")

    # --- Job mail (Gmail sync) ---------------------------------------------
    # First sync (or an expired history checkpoint) looks back this many days.
    MAIL_BACKFILL_DAYS = int(os.getenv("MAIL_BACKFILL_DAYS", "14"))
    # Upper bound of messages fetched per sync, so one run stays bounded.
    MAIL_SYNC_MAX_MESSAGES = int(os.getenv("MAIL_SYNC_MAX_MESSAGES", "300"))
    # A sync marker older than this is considered crashed and may be taken over.
    MAIL_SYNC_STALE_MINUTES = int(os.getenv("MAIL_SYNC_STALE_MINUTES", "15"))
    # Minimum seconds between manual "Sync now" requests.
    MAIL_SYNC_COOLDOWN_SECONDS = int(os.getenv("MAIL_SYNC_COOLDOWN_SECONDS", "30"))

    # --- Web Push (VAPID). Generate with scripts/generate_vapid_keys.py ----------
    VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
    VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
    # Contact for push services, must be a mailto: address (e.g. mailto:you@example.com).
    VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "")
    # --- News providers ---------------------------------------------------
    NEWS_ENABLED_SOURCES = _csv(
        os.getenv("NEWS_ENABLED_SOURCES", "hackernews,devto,reddit,rss")
    )
    NEWS_TOPICS = _csv(
        os.getenv(
            "NEWS_TOPICS",
            "React,Next.js,Python,FastAPI,AI,Machine Learning,Backend,DevOps,Cloud",
        )
    )
    NEWS_HTTP_TIMEOUT_SECONDS = float(os.getenv("NEWS_HTTP_TIMEOUT_SECONDS", "15"))
    NEWS_USER_AGENT = os.getenv(
        "NEWS_USER_AGENT", "mandy-assistant/1.0 (technical news collector)"
    )
    NEWS_PER_TOPIC_LIMIT = int(os.getenv("NEWS_PER_TOPIC_LIMIT", "10"))
    NEWS_REFRESH_STALE_MINUTES = int(os.getenv("NEWS_REFRESH_STALE_MINUTES", "60"))

    HACKERNEWS_SEARCH_URL = os.getenv(
        "HACKERNEWS_SEARCH_URL", "https://hn.algolia.com/api/v1/search_by_date"
    )
    DEVTO_ARTICLES_URL = os.getenv(
        "DEVTO_ARTICLES_URL", "https://dev.to/api/articles"
    )

    # Reddit works without credentials through its public JSON endpoints, but
    # those are heavily rate limited and often blocked from cloud hosts.
    # Setting a client id/secret switches to application-only OAuth.
    REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
    REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
    REDDIT_SUBREDDITS = _csv(
        os.getenv(
            "REDDIT_SUBREDDITS",
            "programming,webdev,Python,reactjs,nextjs,FastAPI,MachineLearning,"
            "artificial,devops,aws,backend",
        )
    )

    # Comma-separated "Name|https://feed.url" entries.
    RSS_FEEDS = os.getenv(
        "RSS_FEEDS",
        "GitHub Blog|https://github.blog/feed/,"
        "Real Python|https://realpython.com/atom.xml,"
        "AWS News Blog|https://aws.amazon.com/blogs/aws/feed/,"
        "Smashing Magazine|https://www.smashingmagazine.com/feed/,"
        "Kubernetes Blog|https://kubernetes.io/feed.xml",
    )

    # --- Ollama ---------------------------------------------------------------
    OLLAMA_ENABLED = os.getenv("OLLAMA_ENABLED", "true").lower() == "true"
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
    OLLAMA_TIMEOUT_SECONDS = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120"))
    OLLAMA_BATCH_SIZE = int(os.getenv("OLLAMA_BATCH_SIZE", "5"))

settings = Settings()
