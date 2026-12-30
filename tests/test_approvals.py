import smtplib
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from finder.approvals import approve, regenerate, reject
from finder.config import load_config
from finder.models import DraftResult, Job, Profile, ScoreResult
from finder.notify import SendResult
from finder.profile import load_profile
from finder.state import StateStore
from finder.submit import SubmitResult
from finder.util import fingerprint

ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
CONFIG = load_config(ROOT / "config.yaml", env={})
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
JOB_ID = "a" * 16

VALID_TEXT = (
    "I help small teams turn manual, repetitive work into dependable automated workflows. "
    "I start by understanding the exact process, the edge cases, and the people who depend "
    "on the result. Then I build the smallest reliable version, test it against real examples, "
    "and document how to run and maintain it. I have delivered this kind of work for clients "
    "who needed clear communication, predictable delivery, and no surprises. I keep the scope "
    "honest, raise risks early, and avoid promising things I cannot verify. For this project "
    "I would first map the current workflow, confirm the inputs and outputs, and identify the "
    "quickest useful milestone. I can work independently, share progress in plain language, "
    "and hand over clean code with notes your team can follow. If that approach fits, I would "
    "be glad to discuss the first step and the timeline. What does your current process look like?"
)
VALID_QUESTION = "What does your current process look like?"


class FakeNotifier:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.texts: list[str] = []
        self.edits: list[tuple[Any, Any]] = []

    def send_text(self, text: str) -> SendResult:
        self.texts.append(text)
        return SendResult(self.ok, error=None if self.ok else "send failed")

    def edit_card(self, message_id: Any, card: Any) -> SendResult:
        self.edits.append((message_id, card))
        return SendResult(self.ok, error=None if self.ok else "edit failed")


def job() -> Job:
    fp = fingerprint("Python automation", "Acme", "https://jobs.test/1")
    return Job(id=JOB_ID, source="wwr", title="Python automation", desc="Build automation.",
               url="https://jobs.test/1", fingerprint=fp, company="Acme",
               contact_email="client@example.com")


def valid_draft() -> DraftResult:
    return DraftResult(proposal=VALID_TEXT, used_fact_ids=["F1"], question=VALID_QUESTION)


def bad_draft() -> DraftResult:
    return DraftResult(proposal="Too short.", used_fact_ids=["F1"], question="Why?")


def suggestion(result: DraftResult | None, error: str | None = None,
               tokens: int = 10, notices: list[str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(result=result, error=error, tokens_used=tokens,
                           notices=notices or [])


class ApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.json"
        self.store = StateStore(self.path, NOW)
        self.notifier = FakeNotifier()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def pending(self, created: datetime | None = None) -> None:
        self.store.put_pending(job().to_dict(), valid_draft().to_dict(),
                               ScoreResult(8).to_dict(), now=created or NOW)
        self.store.pending[JOB_ID]["tg_message_id"] = 77

    def test_approve_sends_copy_ready_and_marks_handled(self) -> None:
        self.pending()
        outcome = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(outcome.answer, "Approved; copy-ready sent.")
        self.assertTrue(outcome.fallback)
        self.assertIn("COPY-READY PROPOSAL", outcome.delivered or "")
        self.assertEqual(self.notifier.texts, [outcome.delivered])
        self.assertNotIn(JOB_ID, self.store.pending)
        self.assertIn(JOB_ID, self.store.handled)
        self.assertEqual(self.store.daily(NOW)["approved"], 1)
        self.assertEqual(self.store.data["metrics"]["recent_decisions"][-1]["status"], "approved")
        self.assertTrue(self.path.exists())

    def test_double_tap_does_not_resend(self) -> None:
        self.pending()
        approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        second = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(second.answer, "Already handled.")
        self.assertEqual(len(self.notifier.texts), 1)
        self.assertEqual(self.store.daily(NOW)["approved"], 1)

    def test_unknown_approve(self) -> None:
        outcome = approve("missing", self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertIn("Not found", outcome.answer)
        self.assertEqual(self.notifier.texts, [])

    def test_expired_approve_is_dropped_without_sending(self) -> None:
        self.pending(NOW - timedelta(hours=73))
        outcome = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertTrue(outcome.expired)
        self.assertIn("Expired", outcome.answer)
        self.assertNotIn(JOB_ID, self.store.pending)
        self.assertIn(JOB_ID, self.store.handled)
        self.assertEqual(self.store.daily(NOW)["expired"], 1)
        self.assertEqual(self.notifier.texts, [])

    def test_pending_still_approvable_after_25h_telegram_outage(self) -> None:
        self.pending(created=NOW - timedelta(hours=25))
        outcome = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(outcome.answer, "Approved; copy-ready sent.")
        self.assertFalse(outcome.expired)
        self.assertIn(JOB_ID, self.store.handled)
        self.assertNotIn(JOB_ID, self.store.pending)

    def test_approve_email_auth_failure_falls_back_to_copy_ready(self) -> None:
        class AuthFailSMTP:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> "AuthFailSMTP":
                return self

            def __exit__(self, *exc: object) -> bool:
                return False

            def login(self, user: str, password: str) -> None:
                raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

        self.pending()
        config = replace(CONFIG, email=replace(CONFIG.email, enabled=True),
                         secrets=replace(CONFIG.secrets, smtp_user="me@gmail.com",
                                         smtp_password="wrong-pass"))
        with patch("finder.submit.smtplib.SMTP_SSL", AuthFailSMTP):
            outcome = approve(JOB_ID, self.store, config, PROFILE, self.notifier, NOW)
        self.assertEqual(outcome.answer, "Approved; copy-ready sent.")
        self.assertTrue(outcome.fallback)
        self.assertIn("COPY-READY PROPOSAL", outcome.delivered or "")
        self.assertEqual(self.notifier.texts, [outcome.delivered])
        self.assertEqual(self.store.data["approval_outbox"], {})
        self.assertEqual(self.store.daily(NOW)["approved"], 1)

    def test_approve_with_email_enabled_sends_confirmation(self) -> None:
        self.pending()
        config = replace(CONFIG, email=replace(CONFIG.email, enabled=True),
                         secrets=replace(CONFIG.secrets, smtp_user="me@gmail.com",
                                         smtp_password="app-pass"))
        sent = SubmitResult(True, "email", "body", "client@example.com")
        with patch("finder.outbox.submit_pending", return_value=sent) as send:
            outcome = approve(JOB_ID, self.store, config, PROFILE, self.notifier, NOW)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(outcome.answer, "Approved.")
        self.assertFalse(outcome.fallback)
        self.assertEqual(outcome.delivered, "Emailed client@example.com with the approved proposal.")
        self.assertEqual(self.notifier.texts, [outcome.delivered])
        self.assertEqual(self.store.data["approval_outbox"], {})
        self.assertEqual(self.store.daily(NOW)["approved"], 1)

    def test_retry_after_delivery_failure_drains_outbox_once(self) -> None:
        self.pending()
        self.notifier.ok = False
        first = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(first.answer, "Approved, but delivery failed.")
        self.assertIn(JOB_ID, self.store.handled)
        self.assertIn(JOB_ID, self.store.data["approval_outbox"])
        self.assertNotIn(JOB_ID, self.store.pending)
        self.notifier.ok = True
        self.notifier.texts.clear()
        second = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(second.answer, "Approved; copy-ready sent.")
        self.assertIn("COPY-READY PROPOSAL", second.delivered or "")
        self.assertEqual(self.notifier.texts, [second.delivered])
        self.assertEqual(self.store.data["approval_outbox"], {})
        self.assertEqual(self.store.daily(NOW)["approved"], 1)
        third = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(third.answer, "Already handled.")
        self.assertEqual(self.notifier.texts, [second.delivered])

    def test_approve_delivery_failure_still_marks_handled(self) -> None:
        self.pending()
        self.notifier.ok = False
        outcome = approve(JOB_ID, self.store, CONFIG, PROFILE, self.notifier, NOW)
        self.assertEqual(outcome.answer, "Approved, but delivery failed.")
        self.assertEqual(outcome.error, "send failed")
        self.assertIn(JOB_ID, self.store.handled)

    def test_reject_and_double_tap(self) -> None:
        self.pending()
        outcome = reject(JOB_ID, self.store, CONFIG, NOW)
        self.assertEqual(outcome.answer, "Rejected.")
        self.assertNotIn(JOB_ID, self.store.pending)
        self.assertIn(JOB_ID, self.store.handled)
        self.assertEqual(self.store.daily(NOW)["rejected"], 1)
        second = reject(JOB_ID, self.store, CONFIG, NOW)
        self.assertEqual(second.answer, "Already handled.")
        self.assertEqual(self.store.daily(NOW)["rejected"], 1)

    def test_unknown_reject(self) -> None:
        outcome = reject("missing", self.store, CONFIG, NOW)
        self.assertIn("Not found", outcome.answer)

    def test_regenerate_replaces_draft_and_edits_card(self) -> None:
        self.pending()
        with patch("finder.approvals.draft_proposal", return_value=suggestion(valid_draft())) as called:
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertEqual(outcome.answer, "Regenerated.")
        self.assertEqual(called.call_count, 1)
        self.assertEqual(self.store.pending[JOB_ID]["draft"]["proposal"], VALID_TEXT)
        self.assertEqual(self.store.pending[JOB_ID]["status"], "pending")
        self.assertEqual(self.notifier.edits[0][0], 77)
        self.assertIn("Python automation", self.notifier.edits[0][1].plain)

    def test_regenerate_fallback_card_updates_message_id(self) -> None:
        self.pending()

        class NewCardNotifier(FakeNotifier):
            def edit_card(self, message_id: Any, card: Any) -> SendResult:
                super().edit_card(message_id, card)
                return SendResult(True, 88)

        notifier = NewCardNotifier()
        with patch("finder.approvals.draft_proposal", return_value=suggestion(valid_draft())):
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), notifier, NOW)
        self.assertEqual(outcome.answer, "Regenerated.")
        self.assertEqual(self.store.pending[JOB_ID]["tg_message_id"], 88)

    def test_regenerate_needs_edit_after_two_invalid(self) -> None:
        self.pending()
        with patch("finder.approvals.draft_proposal",
                   side_effect=[suggestion(bad_draft()), suggestion(bad_draft())]):
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertIn("needs-edit", outcome.answer)
        self.assertTrue(self.store.pending[JOB_ID]["draft"]["needs_edit"])
        self.assertTrue(self.store.pending[JOB_ID]["draft"]["violations"])
        self.assertEqual(len(self.notifier.edits), 1)

    def test_regenerate_drop_after_two_invalid(self) -> None:
        self.pending()
        config = replace(CONFIG, validation=replace(CONFIG.validation, on_second_fail="drop"))
        with patch("finder.approvals.draft_proposal",
                   side_effect=[suggestion(bad_draft()), suggestion(bad_draft())]):
            outcome = regenerate(JOB_ID, self.store, config, PROFILE, object(), self.notifier, NOW)
        self.assertIn("dropped", outcome.answer)
        self.assertNotIn(JOB_ID, self.store.pending)
        self.assertIn(JOB_ID, self.store.handled)
        self.assertEqual(self.store.daily(NOW)["dropped"], 1)
        self.assertEqual(self.notifier.edits, [])

    def test_regenerate_llm_failure_keeps_pending(self) -> None:
        self.pending()
        with patch("finder.approvals.draft_proposal",
                   return_value=suggestion(None, error="TPD", tokens=12)):
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertIn("Regeneration failed", outcome.answer)
        self.assertEqual(outcome.error, "TPD")
        self.assertEqual(outcome.tokens_used, 12)
        self.assertIn(JOB_ID, self.store.pending)
        self.assertEqual(self.notifier.edits, [])

    def test_regenerate_skips_when_daily_budget_is_high(self) -> None:
        self.pending()
        self.store.bump("tokens", 160000, NOW)
        with patch("finder.approvals.draft_proposal") as called:
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertIn("Daily token budget", outcome.answer)
        called.assert_not_called()
        self.assertIn(JOB_ID, self.store.pending)

    def test_regenerate_expired(self) -> None:
        self.pending(NOW - timedelta(hours=73))
        with patch("finder.approvals.draft_proposal") as called:
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertTrue(outcome.expired)
        called.assert_not_called()
        self.assertNotIn(JOB_ID, self.store.pending)

    def test_regenerate_unknown(self) -> None:
        outcome = regenerate("missing", self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertIn("Not found", outcome.answer)

    def test_regenerate_edit_failure_is_reported(self) -> None:
        self.pending()
        self.notifier.ok = False
        with patch("finder.approvals.draft_proposal", return_value=suggestion(valid_draft())):
            outcome = regenerate(JOB_ID, self.store, CONFIG, PROFILE, object(), self.notifier, NOW)
        self.assertIn("edit failed", outcome.answer)
        self.assertEqual(outcome.error, "edit failed")
        self.assertIn(JOB_ID, self.store.pending)


if __name__ == "__main__":
    unittest.main()
