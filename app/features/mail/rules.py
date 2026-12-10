"""Cheap, deterministic rules for job-related email.

`could_be_job_related` is a generous pre-filter: it decides which messages are
worth sending to Ollama at all, so it prefers recall over precision. Ollama
then makes the real decision.

`classify` is the fallback used when Ollama is unavailable. It is strict: it
only keeps messages with a clear signal, because a missed job email can be
re-classified later while a false one clutters the page.
"""

import re
from dataclasses import dataclass

from app.features.mail.constants import MailCategory

# Applicant tracking systems and job boards. Matched against the sender's domain.
JOB_DOMAINS = (
    "greenhouse.io", "greenhouse-mail.io", "lever.co", "hire.lever.co", "myworkday.com",
    "myworkdayjobs.com", "workday.com", "ashbyhq.com", "smartrecruiters.com", "icims.com",
    "jobvite.com", "taleo.net", "successfactors.com", "bamboohr.com", "recruitee.com",
    "workable.com", "breezy.hr", "jazzhr.com", "teamtailor.com", "personio.de", "rippling.com",
    "naukri.com", "indeed.com", "indeedemail.com", "wellfound.com", "angel.co", "hirist.com",
    "hirist.tech", "instahyre.com", "iimjobs.com", "foundit.in", "monster.com", "glassdoor.com",
    "cutshort.io", "jobgether.com", "hackerrank.com", "hackerearth.com", "codility.com",
    "codesignal.com", "testgorilla.com", "mettl.com", "hirevue.com", "turing.com", "toptal.com",
    "uplers.com", "apna.co", "shine.com", "dice.com", "ziprecruiter.com", "otta.com",
)

# LinkedIn sends both job mail and social noise; only these senders are job-related.
LINKEDIN_JOB_SENDERS = ("jobs-noreply@linkedin.com", "jobalerts-noreply@linkedin.com", "inmail-hit-reply@linkedin.com")

_CANDIDATE_RE = re.compile(
    r"\b(appl(y|ied|ication|icant)s?|interview(s|ing)?|assessment|coding (test|challenge|round)|"
    r"take[- ]home|offer letter|job offer|offer of employment|unfortunately|regret to inform|"
    r"not (be )?moving forward|position|role|opening|vacanc(y|ies)|recruit(er|ing|ment)|"
    r"talent (acquisition|team)|hiring|candidate|candidature|shortlist(ed)?|next steps?|"
    r"jobs? (alert|matching|for you|recommendation)|new jobs?|is hiring|resume|cv\b|"
    r"background (check|verification)|onboarding|joining date)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MailFacts:
    """The parts of a message used for classification."""

    from_name: str | None
    from_email: str
    subject: str
    snippet: str
    body: str = ""


def sender_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower().strip(">") if "@" in email else ""


_RECRUITING_LOCAL_RE = re.compile(
    r"^(hiring|careers?|jobs?|recruit(ing|ment|er|ers)?|talent(-acquisition)?|hr|people|interviews?|ta)([.+_-]|$)",
    re.IGNORECASE,
)


def is_recruiting_address(email: str) -> bool:
    """hiring@acme.com, careers@..., talent@...: a company's own recruiting mailbox."""

    return bool(_RECRUITING_LOCAL_RE.match(email.split("@", 1)[0]))


def is_job_sender(email: str) -> bool:
    email = email.lower()
    if email in LINKEDIN_JOB_SENDERS:
        return True
    domain = sender_domain(email)
    return any(domain == d or domain.endswith("." + d) for d in JOB_DOMAINS)


# Social-network notifications that mention hiring people but are not job mail.
_SOCIAL_NOISE_RE = re.compile(
    r"\b(reacted to|commented on|replied to|shared a post|liked your|mentioned you|endorsed you|"
    r"wants to connect|accepted your invitation|viewed your profile|new followers?|posted:)\b",
    re.IGNORECASE,
)


def is_job_platform(email: str) -> bool:
    """Any address of a job board / ATS, including all of LinkedIn. Job alerts only come from these."""

    domain = sender_domain(email)
    return is_job_sender(email) or domain == "linkedin.com" or domain.endswith(".linkedin.com")


def could_be_job_related(facts: MailFacts) -> bool:
    """Generous pre-filter: worth asking Ollama about?"""

    if _SOCIAL_NOISE_RE.search(facts.subject):
        return False
    if is_job_sender(facts.from_email):
        return True
    return bool(_CANDIDATE_RE.search(f"{facts.subject}\n{facts.snippet}"))


# Ordered: the first matching rule wins.
_RULES: list[tuple[MailCategory, re.Pattern[str]]] = [
    (MailCategory.OFFER, re.compile(r"\b(offer letter|job offer|offer of employment|pleased to offer|happy to offer)\b", re.IGNORECASE)),
    (MailCategory.REJECTION, re.compile(
        r"\b(unfortunately|regret to inform|not (be )?moving forward|decided to (move|proceed) (forward )?with other|"
        r"will not be (moving|proceeding)|position has been filled|not selected)\b", re.IGNORECASE)),
    (MailCategory.ASSESSMENT, re.compile(
        r"\b(assessment|coding (test|challenge|round)|take[- ]home|online test|hackerrank|codility|codesignal|testgorilla)\b", re.IGNORECASE)),
    (MailCategory.INTERVIEW, re.compile(
        r"\b(interview (invitation|invite|scheduled|confirmation|request)|schedule (an |your )?interview|"
        r"invite you (to|for) an? interview|interview with|interview round)\b", re.IGNORECASE)),
    (MailCategory.APPLICATION_RECEIVED, re.compile(
        r"\b(thank(s| you) for (applying|your application|your interest)|application (was )?(sent|received|submitted)|"
        r"we('ve| have) received your application|you applied for)\b", re.IGNORECASE)),
    (MailCategory.APPLICATION_UPDATE, re.compile(
        r"\b(next steps? (in|for) your (job )?application|application (status|update)|shortlisted|moved to the next)\b", re.IGNORECASE)),
    (MailCategory.JOB_ALERT, re.compile(
        r"\b(jobs? (alert|matching|for you|recommendations?)|new .{0,40}jobs?|is hiring|jobs? at|opening at|matching your (profile|search))\b", re.IGNORECASE)),
]


# Wording that ties a message to the user's own application. Required for mail
# from senders that are not job platforms, so "get ready for your interview" ads
# or "coding challenge" newsletters are not mistaken for real job mail.
_APPLICANT_CONTEXT_RE = re.compile(
    r"\b(your (application|candidacy|candidature|profile|resume|cv)|the (position|role)|this (position|role)|"
    r"applied|applying|application for|candidate|hiring (team|manager)|recruit(er|ing team)|talent acquisition|"
    r"(for|of) (the|a|an|this) [^.\n]{0,50}\b(role|position|opening))\b",
    re.IGNORECASE,
)


def classify(facts: MailFacts) -> MailCategory | None:
    """Strict fallback classifier. None means "not job-related"."""

    text = f"{facts.subject}\n{facts.snippet}"
    trusted_sender = is_job_sender(facts.from_email)
    for category, pattern in _RULES:
        if not pattern.search(text):
            continue
        if not trusted_sender:
            # Alerts and status updates only come from job platforms; anything else needs applicant context.
            if category in (MailCategory.JOB_ALERT, MailCategory.APPLICATION_UPDATE):
                continue
            if not (is_recruiting_address(facts.from_email) or _APPLICANT_CONTEXT_RE.search(text)):
                continue
        return category
    return None


_APPLIED_RE = re.compile(
    r"\b(your application (was|has been) (sent|submitted|received)|application has been (sent|submitted|received)|"
    r"thank(s| you)( very much)? for (applying|your (recent )?application)|you applied for|your application to|"
    r"we('ve| have) received your application|application (received|submitted)|"
    r"(notification|confirmation|acknowledg(e)?ment) of (receipt|your application))\b",
    re.IGNORECASE,
)


def applied_confirmation(facts: MailFacts) -> bool:
    """Unambiguous "you applied" wording in the subject or preview, used to correct the AI's label."""

    return bool(_APPLIED_RE.search(f"{facts.subject}\n{facts.snippet}"))
