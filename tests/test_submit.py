import smtplib
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from finder.config import load_config
from finder.models import DraftResult, Job, Profile
from finder.profile import load_profile
from finder.settings import Secrets
from finder.submit import copy_ready_text, email_eligible, recipient_allowed, send_email
from finder.util import fingerprint

ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
CONFIG = load_config(ROOT / "config.yaml", env={})
PROPOSAL = "I can build this Python automation and keep you updated. What is the first milestone?"


class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host: str, port: int, timeout: int) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.logins: list[tuple[str, str]] = []
        self.sent: list[tuple[object, str | None, list[str] | None]] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def login(self, user: str, password: str) -> None:
        self.logins.append((user, password))

    def send_message(self, message: object, from_addr: str | None = None,
                     to_addrs: list[str] | None = None) -> None:
        self.sent.append((message, from_addr, to_addrs))


class AuthFailSMTP(FakeSMTP):
    def login(self, user: str, password: str) -> None:
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")


class DisconnectedSMTP(FakeSMTP):
    def send_message(self, message: object, from_addr: str | None = None,
                     to_addrs: list[str] | None = None) -> None:
        raise smtplib.SMTPServerDisconnected("gone")


def job(email: str | None = "client@example.com", title: str = "Python automation") -> Job:
    fp = fingerprint(title, "Acme", "https://jobs.test/1")
    return Job(id=fp[:16], source="test", title=title, desc="Build automation.",
               url="https://jobs.test/1", fingerprint=fp, company="Acme",
               contact_email=email)


def draft(needs_edit: bool = False) -> DraftResult:
    return DraftResult(proposal=PROPOSAL, used_fact_ids=["F1"], question="",
                       needs_edit=needs_edit)


def email_config(enabled: bool = True, blocklist: tuple[str, ...] | None = None):
    email = replace(CONFIG.email, enabled=enabled,
                    blocklist=blocklist if blocklist is not None else CONFIG.email.blocklist)
    return replace(CONFIG, email=email,
                   secrets=Secrets(smtp_user="me@gmail.com", smtp_password="app-pass"))


class RecipientTests(unittest.TestCase):
    def test_allowed_recipient(self) -> None:
        self.assertTrue(recipient_allowed("client@example.com", CONFIG))

    def test_invalid_or_missing_recipient(self) -> None:
        self.assertFalse(recipient_allowed(None, CONFIG))
        self.assertFalse(recipient_allowed("not-an-email", CONFIG))
        self.assertFalse(recipient_allowed("two@@example.com", CONFIG))

    def test_blocklisted_prefix_and_domain(self) -> None:
        self.assertFalse(recipient_allowed("noreply@example.com", CONFIG))
        self.assertFalse(recipient_allowed("jobs@noreply.example.com",
                                           email_config(blocklist=("noreply.example.com",))))
        self.assertTrue(recipient_allowed("client@example.com",
                                          email_config(blocklist=("spam.example",))))

    def test_email_eligible_requires_every_condition(self) -> None:
        config = email_config()
        self.assertTrue(email_eligible(job(), draft(), config))
        self.assertFalse(email_eligible(job("noreply@example.com"), draft(), config))
        self.assertFalse(email_eligible(job("not-an-email"), draft(), config))
        self.assertFalse(email_eligible(job(None), draft(), config))
        self.assertFalse(email_eligible(job(), draft(needs_edit=True), config))
        self.assertFalse(email_eligible(job(), draft(), CONFIG))
        self.assertFalse(email_eligible(job(), draft(), replace(config, secrets=Secrets())))


class CopyReadyTests(unittest.TestCase):
    def test_body_identifies_recipient_and_manual_step(self) -> None:
        body = copy_ready_text(job(), draft(), PROFILE)
        self.assertIn("COPY-READY PROPOSAL", body)
        self.assertIn("To: client@example.com", body)
        self.assertIn("Python automation", body)
        self.assertIn("https://jobs.test/1", body)
        self.assertIn("Sam Example <sam@example.com>", body)
        self.assertIn("Nothing was sent automatically.", body)

    def test_disabled_email_returns_copy_ready(self) -> None:
        result = send_email(job(), draft(), PROFILE, CONFIG)
        self.assertFalse(result.sent)
        self.assertEqual(result.method, "copy_ready")
        self.assertEqual(result.error, "email disabled")
        self.assertEqual(result.recipient, "client@example.com")
        self.assertIn("COPY-READY", result.body)

    def test_needs_edit_is_never_emailed(self) -> None:
        with patch("finder.submit.smtplib.SMTP_SSL", FakeSMTP):
            result = send_email(job(), draft(needs_edit=True), PROFILE, email_config())
        self.assertFalse(result.sent)
        self.assertEqual(result.error, "draft needs edit")
        self.assertEqual(FakeSMTP.instances, [])

    def test_missing_smtp_secrets_returns_copy_ready(self) -> None:
        config = replace(email_config(), secrets=Secrets())
        with patch("finder.submit.smtplib.SMTP_SSL", FakeSMTP):
            result = send_email(job(), draft(), PROFILE, config)
        self.assertFalse(result.sent)
        self.assertEqual(result.error, "SMTP secrets missing")
        self.assertEqual(FakeSMTP.instances, [])

    def test_blocked_recipient_returns_copy_ready(self) -> None:
        with patch("finder.submit.smtplib.SMTP_SSL", FakeSMTP):
            result = send_email(job("noreply@example.com"), draft(), PROFILE, email_config())
        self.assertFalse(result.sent)
        self.assertEqual(result.error, "recipient blocked or invalid")
        self.assertEqual(FakeSMTP.instances, [])


class SendTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeSMTP.instances = []

    def test_smtp_success_uses_card_recipient(self) -> None:
        with patch("finder.submit.smtplib.SMTP_SSL", FakeSMTP):
            result = send_email(job(title="Automation\nBcc: evil"), draft(),
                                PROFILE, email_config())
        self.assertTrue(result.sent)
        self.assertEqual(result.method, "email")
        self.assertEqual(result.recipient, "client@example.com")
        smtp = FakeSMTP.instances[0]
        self.assertEqual((smtp.host, smtp.port, smtp.timeout), ("smtp.gmail.com", 465, 15))
        self.assertEqual(smtp.logins, [("me@gmail.com", "app-pass")])
        message, from_addr, to_addrs = smtp.sent[0]
        self.assertEqual(from_addr, "me@gmail.com")
        self.assertEqual(to_addrs, ["client@example.com"])
        self.assertEqual(message["To"], "client@example.com")
        self.assertNotIn("\n", message["Subject"])
        self.assertIn("Automation", message["Subject"])
        self.assertIn(PROPOSAL, message.get_content())
        self.assertEqual(message["From"], "Sam Example <me@gmail.com>")

    def test_smtp_auth_failure_falls_back(self) -> None:
        with patch("finder.submit.smtplib.SMTP_SSL", AuthFailSMTP):
            result = send_email(job(), draft(), PROFILE, email_config())
        self.assertFalse(result.sent)
        self.assertEqual(result.method, "copy_ready")
        self.assertEqual(result.error, "SMTP authentication failed")
        self.assertIn("COPY-READY", result.body)

    def test_smtp_connection_failure_falls_back(self) -> None:
        with patch("finder.submit.smtplib.SMTP_SSL", DisconnectedSMTP):
            result = send_email(job(), draft(), PROFILE, email_config())
        self.assertFalse(result.sent)
        self.assertEqual(result.error, "SMTP error: SMTPServerDisconnected")

    def test_no_recipient_falls_back(self) -> None:
        with patch("finder.submit.smtplib.SMTP_SSL", FakeSMTP):
            result = send_email(job(None), draft(), PROFILE, email_config())
        self.assertFalse(result.sent)
        self.assertEqual(result.error, "recipient blocked or invalid")
        self.assertEqual(FakeSMTP.instances, [])


if __name__ == "__main__":
    unittest.main()
