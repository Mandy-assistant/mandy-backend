from enum import StrEnum


class MailCategory(StrEnum):
    """Kinds of job-related email Mandy keeps. Everything else is dropped."""

    APPLICATION_RECEIVED = "application_received"
    APPLICATION_UPDATE = "application_update"
    INTERVIEW = "interview"
    ASSESSMENT = "assessment"
    OFFER = "offer"
    REJECTION = "rejection"
    RECRUITER_OUTREACH = "recruiter_outreach"
    JOB_ALERT = "job_alert"


# Display order and labels, shared with the frontend through GET /mail/categories.
CATEGORY_LABELS: dict[MailCategory, str] = {
    MailCategory.INTERVIEW: "Interview",
    MailCategory.ASSESSMENT: "Assessment",
    MailCategory.OFFER: "Offer",
    MailCategory.APPLICATION_UPDATE: "Application update",
    MailCategory.APPLICATION_RECEIVED: "Application received",
    MailCategory.REJECTION: "Rejection",
    MailCategory.RECRUITER_OUTREACH: "Recruiter outreach",
    MailCategory.JOB_ALERT: "Job alert",
}

DEFAULT_NOTIFY_CATEGORIES: list[str] = [
    MailCategory.INTERVIEW,
    MailCategory.ASSESSMENT,
    MailCategory.OFFER,
    MailCategory.APPLICATION_UPDATE,
    MailCategory.REJECTION,
]

URGENT_CATEGORIES = {MailCategory.INTERVIEW, MailCategory.ASSESSMENT, MailCategory.OFFER}

CONNECTION_ACTIVE = "active"
CONNECTION_REAUTH = "reauth_required"
