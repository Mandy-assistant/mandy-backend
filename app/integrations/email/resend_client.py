import logging
import resend

from app.core.config import settings

logger = logging.getLogger(__name__)


async def send_email(subject: str, html: str):
    if not settings.RESEND_API_KEY:
        raise ValueError("Resend API key is not configured")

    resend.api_key = settings.RESEND_API_KEY

    params = {
        "from": settings.EMAIL_FROM,
        "to": [settings.ADMIN_EMAIL],
        "subject": subject,
        "html": html,
    }

    try:
        response = await resend.Emails.send_async(params)
        logger.info("OTP email sent successfully")
        return response

    except Exception:
        logger.exception("Failed to send email through Resend")
        raise