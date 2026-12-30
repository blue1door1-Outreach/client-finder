import unittest
from datetime import datetime, timedelta, timezone

from finder.models import Job
from finder.prefilter import prefilter_job
from finder.settings import PrefilterConfig
from finder.util import fingerprint

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
DESC = ("We need a Python engineer to build APIs, automation, and integrations. "
        "This is a remote contract with a real budget and a clear scope. " * 3)


def job(desc: str = DESC, title: str = "Python backend engineer", posted: str | None = None,
        url: str = "https://jobs.test/1", email: str | None = None) -> Job:
    fp = fingerprint(title, "Acme", url)
    return Job(id=fp[:16], source="test", title=title, desc=desc, url=url,
               fingerprint=fp, company="Acme", posted_at=posted, contact_email=email)


def cfg(**overrides: object) -> PrefilterConfig:
    base = dict(include_keywords=("python", "api"), exclude_keywords=("unpaid",),
                min_desc_chars=180, max_age_days=14)
    base.update(overrides)
    return PrefilterConfig(**base)  # type: ignore[arg-type]


class PrefilterTests(unittest.TestCase):
    def test_keeps_good_job(self) -> None:
        result = prefilter_job(job(), cfg(), NOW)
        self.assertTrue(result.keep)
        self.assertIn("match:python", result.reasons)

    def test_requires_include_keyword(self) -> None:
        result = prefilter_job(job(title="Sales role", desc="Sell things. " * 40), cfg(), NOW)
        self.assertFalse(result.keep)
        self.assertIn("reject:no_include_keyword", result.reasons)

    def test_exclude_keyword(self) -> None:
        result = prefilter_job(job(desc=DESC + " This is unpaid."), cfg(), NOW)
        self.assertFalse(result.keep)
        self.assertTrue(any(reason.startswith("reject:exclude:") for reason in result.reasons))

    def test_scam_patterns(self) -> None:
        cases = {
            "upfront_fee": "There is a $50 upfront fee before onboarding. ",
            "pay_to_apply": "You must pay to apply for this position. ",
            "crypto_payment": "Salary paid in Bitcoin only. ",
            "whatsapp_telegram_only": "Contact me only on WhatsApp for the interview. ",
            "wire_or_gift_card": "We require a wire transfer deposit. ",
        }
        for flag, sentence in cases.items():
            with self.subTest(flag=flag):
                result = prefilter_job(job(desc=DESC + sentence), cfg(), NOW)
                self.assertFalse(result.keep)
                self.assertIn(f"scam:{flag}", result.reasons)

    def test_telegram_team_chat_is_not_a_scam(self) -> None:
        result = prefilter_job(job(desc=DESC + " We use Telegram for team chat; apply via email."), cfg(), NOW)
        self.assertTrue(result.keep, result.reasons)

    def test_too_short(self) -> None:
        result = prefilter_job(job(desc="Python API."), cfg(), NOW)
        self.assertFalse(result.keep)
        self.assertIn("reject:too_short", result.reasons)

    def test_too_old_and_undated(self) -> None:
        old = (NOW - timedelta(days=40)).isoformat()
        result = prefilter_job(job(posted=old), cfg(), NOW)
        self.assertFalse(result.keep)
        self.assertIn("reject:too_old", result.reasons)
        result = prefilter_job(job(), cfg(), NOW)
        self.assertTrue(result.keep)
        self.assertIn("note:undated", result.reasons)

    def test_contact_extraction_and_blocklist(self) -> None:
        desc = DESC + " Email hiring@acme.test to apply."
        result = prefilter_job(job(desc=desc), cfg(), NOW)
        self.assertEqual(result.contact_email, "hiring@acme.test")
        blocked = prefilter_job(job(desc=desc), cfg(), NOW, ("hiring@",))
        self.assertIsNone(blocked.contact_email)
        self.assertIn("note:blocked_contact", blocked.reasons)

    def test_missing_url_rejected(self) -> None:
        result = prefilter_job(job(url=""), cfg(), NOW)
        self.assertFalse(result.keep)
        self.assertIn("reject:missing_url", result.reasons)


if __name__ == "__main__":
    unittest.main()
