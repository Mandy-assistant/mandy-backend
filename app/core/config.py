import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")
    ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")
    RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
    EMAIL_FROM = os.getenv("EMAIL_FROM", "")
    OTP_HASH_SECRET = os.getenv("OTP_HASH_SECRET", "")

settings = Settings()