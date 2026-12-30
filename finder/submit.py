from __future__ import annotations

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

from .contacts import is_safe_email
from .models import DraftResult, Job, Profile
from .settings import Config


@dataclass(slots=True)
class SubmitResult:
    sent: bool
    method: str
    body: str
    recipient: str | None = None
    error: str | None = None


def recipient_allowed(recipient: str | None, config: Config) -> bool:
    if not recipient or not is_safe_email(recipient):
        return False
    lowered = recipient.casefold()
    for blocked in config.email.blocklist:
        if lowered.startswith(blocked) or lowered.endswith("@" + blocked):
            return False
    return True


def copy_ready_text(job: Job, draft: DraftResult, profile: Profile) -> str:
    recipient = job.contact_email or "none shown"
    return (
        "COPY-READY PROPOSAL\n"
        f"To: {recipient}\n"
        f"Job: {job.title}\n"
        f"Link: {job.url}\n"
        f"From: {profile.name} <{profile.email}>\n"
        "---\n"
        f"{draft.full_text}\n"
        "---\n"
        "Send this manually from your own email. Nothing was sent automatically."
    )


def email_eligible(job: Job, draft: DraftResult, config: Config) -> bool:
    if not config.email.enabled or draft.needs_edit:
        return False
    if not recipient_allowed(job.contact_email, config):
        return False
    return bool(config.secrets.smtp_user and config.secrets.smtp_password)


def send_email(job: Job, draft: DraftResult, profile: Profile, config: Config) -> SubmitResult:
    body = copy_ready_text(job, draft, profile)
    if not config.email.enabled:
        return SubmitResult(False, "copy_ready", body, job.contact_email, "email disabled")
    if draft.needs_edit:
        return SubmitResult(False, "copy_ready", body, job.contact_email, "draft needs edit")
    if not recipient_allowed(job.contact_email, config):
        return SubmitResult(False, "copy_ready", body, job.contact_email, "recipient blocked or invalid")
    if not config.secrets.smtp_user or not config.secrets.smtp_password:
        return SubmitResult(False, "copy_ready", body, job.contact_email, "SMTP secrets missing")
    recipient = str(job.contact_email)
    message = EmailMessage()
    message["From"] = formataddr((profile.name, config.secrets.smtp_user))
    message["To"] = recipient
    message["Subject"] = (config.email.subject_prefix + " " + job.title).replace("\r", " ").replace("\n", " ")[:180]
    message.set_content(
        f"{draft.full_text}\n\n{profile.name}\n{profile.email}\n\nJob link: {job.url}\n"
    )
    try:
        with smtplib.SMTP_SSL(config.email.smtp_host, config.email.smtp_port,
                              timeout=config.email.timeout_seconds) as smtp:
            smtp.login(config.secrets.smtp_user, config.secrets.smtp_password)
            smtp.send_message(message, from_addr=config.secrets.smtp_user, to_addrs=[recipient])
    except smtplib.SMTPAuthenticationError:
        return SubmitResult(False, "copy_ready", body, recipient, "SMTP authentication failed")
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        return SubmitResult(False, "copy_ready", body, recipient, f"SMTP error: {type(exc).__name__}")
    return SubmitResult(True, "email", body, recipient)


def submit_pending(job: Job, draft: DraftResult, profile: Profile, config: Config) -> SubmitResult:
    return send_email(job, draft, profile, config)
