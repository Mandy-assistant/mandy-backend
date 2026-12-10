import pytest

from app.features.mail.constants import MailCategory
from app.features.mail.rules import MailFacts, applied_confirmation, classify, could_be_job_related, is_job_platform


def facts(sender: str, subject: str, snippet: str = "", name: str | None = None) -> MailFacts:
    return MailFacts(from_name=name, from_email=sender, subject=subject, snippet=snippet)


# Real-world shapes seen in a developer's inbox.
@pytest.mark.parametrize("sender, subject, expected", [
    ("jobs-noreply@linkedin.com", "Mathan, your application was sent to Okta, Inc.", MailCategory.APPLICATION_RECEIVED),
    ("procore@myworkday.com", "Thank you for applying to Procore", MailCategory.APPLICATION_RECEIVED),
    ("info@naukri.com", "You applied for 4 jobs on 09 Dec", MailCategory.APPLICATION_RECEIVED),
    ("interviews@opsio.in", "Next Step in Your Application: Front-End Developer Assessment", MailCategory.ASSESSMENT),
    ("hiring@acme.dev", "Interview invitation for the Frontend Developer role", MailCategory.INTERVIEW),
    ("talent@acme.dev", "Your application: unfortunately we will not be moving forward", MailCategory.REJECTION),
    ("hr@acme.dev", "Your job offer from Acme for the position", MailCategory.OFFER),
    ("shortlist@jobgether.com", "Next Steps for Your Job Application", MailCategory.APPLICATION_UPDATE),
    ("naukrialerts@naukri.com", "New Front End Developer jobs in Bangalore matching your search", MailCategory.JOB_ALERT),
    ("jobs-noreply@linkedin.com", "Doxel is hiring for a Frontend role", MailCategory.JOB_ALERT),
])
def test_rules_classify_job_mail(sender, subject, expected):
    assert could_be_job_related(facts(sender, subject))
    assert classify(facts(sender, subject)) == expected


@pytest.mark.parametrize("sender, subject", [
    ("no-reply@leetcode.com", "Mathan, join LeetCode Contest and get ready for interview prep"),
    ("yo@dev.to", "Join the Sentry Agent Tracing Challenge: coding challenge with $3,000 in prizes"),
    ("updates@simplilearnmailer.com", "Build AI Applications from Machine Learning to Autonomous Agents"),
    ("alerts@hdfcbank.bank.in", "View: Account update for your HDFC Bank A/c"),
    ("onboarding@resend.dev", "Your Mandy Assistant OTP"),
    ("newsletter@startup.io", "We're hiring! Join our community call"),
])
def test_rules_fallback_rejects_lookalikes(sender, subject):
    assert classify(facts(sender, subject)) is None


def test_prefilter_drops_unrelated_and_social_noise():
    assert not could_be_job_related(facts("alerts@hdfcbank.bank.in", "Account update"))
    assert not could_be_job_related(facts("updates-noreply@linkedin.com", "Dinesh - Talent Acquisition reacted to this post"))
    assert not could_be_job_related(facts("notifications-noreply@linkedin.com", "Runmap shared a post: WE ARE HIRING"))
    # Any ATS sender is a candidate even with a bland subject.
    assert could_be_job_related(facts("no-reply@greenhouse.io", "Update"))


def test_applied_confirmation_and_platforms():
    assert applied_confirmation(facts("x@y.z", "Mathan, your application was sent to Recro"))
    assert not applied_confirmation(facts("x@y.z", "UiPath is hiring for a UI role"))
    assert is_job_platform("messages-noreply@linkedin.com")
    assert is_job_platform("x@talent.icims.com")
    assert not is_job_platform("yo@dev.to")
