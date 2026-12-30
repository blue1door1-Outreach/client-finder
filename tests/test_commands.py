import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any

from finder.commands import handle_message
from finder.config import load_config
from finder.manual import manual_job
from finder.util import utcnow

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "config.yaml", env={})
DESC = ("We need a Python developer to build a small automation for our reporting team. "
        "The work includes cleaning CSV files, calling a REST API, and writing a short runbook. "
        "Please share relevant examples and your availability.")


class FakeStore:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {"paused": False}
        self.pending: dict[str, Any] = {}
        self.seen: dict[str, str] = {}
        self.source_health: dict[str, Any] = {}

    def daily(self, now: Any = None) -> dict[str, Any]:
        date = (now or utcnow()).date().isoformat()
        return self.data.setdefault("metrics", {}).setdefault("daily", {}).setdefault(date, {})


def update(text: str | None = "hello") -> dict[str, Any]:
    message: dict[str, Any] = {"chat": {"id": 42}}
    if text is not None:
        message["text"] = text
    return {"message": message}


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FakeStore()

    def run_command(self, text: str) -> Any:
        return handle_message(update(text), self.store, CONFIG)

    def test_start_and_help_with_bot_suffix(self) -> None:
        outcome = self.run_command("/start@MyClientBot")
        self.assertTrue(outcome.handled)
        self.assertIn("/draft", outcome.reply or "")
        self.assertTrue(self.run_command("/help").handled)

    def test_pause_and_resume(self) -> None:
        paused = self.run_command("/pause")
        self.assertTrue(paused.handled)
        self.assertTrue(self.store.data["paused"])
        resumed = self.run_command("/resume")
        self.assertIn("Resumed", resumed.reply or "")
        self.assertFalse(self.store.data["paused"])

    def test_status_reports_funnel_and_sources(self) -> None:
        self.store.pending["job1"] = {"created": (utcnow() - timedelta(hours=2)).isoformat()}
        self.store.seen = {"a": "x", "b": "y"}
        self.store.daily()["fetched"] = 5
        self.store.source_health = {"wwr": {"fail_streak": 0, "success_streak": 2}}
        reply = self.run_command("/status").reply or ""
        self.assertIn("Mode: DRY_RUN", reply)
        self.assertIn("Pending: 1", reply)
        self.assertIn("Seen: 2", reply)
        self.assertIn("fetched 5", reply)
        self.assertIn("wwr: fail 0, ok 2", reply)

    def test_draft_without_args_waits(self) -> None:
        outcome = self.run_command("/draft")
        self.assertTrue(outcome.handled)
        self.assertTrue(self.store.data["awaiting_draft"])
        self.assertIn("next message", outcome.reply or "")

    def test_url_only_paste_is_refused_and_keeps_waiting(self) -> None:
        self.run_command("/draft")
        outcome = self.run_command("https://www.upwork.com/jobs/~0123456789abcdef short")
        self.assertIsNone(outcome.manual_job)
        self.assertIn("Paste the job text", outcome.reply or "")
        self.assertTrue(self.store.data["awaiting_draft"])

    def test_short_paste_is_refused(self) -> None:
        self.run_command("/draft")
        outcome = self.run_command("Need help with a small job.")
        self.assertIsNone(outcome.manual_job)
        self.assertIn("at least a few sentences", outcome.reply or "")

    def test_full_paste_clears_awaiting_and_returns_job(self) -> None:
        self.run_command("/draft")
        outcome = self.run_command(DESC)
        self.assertFalse(outcome.manual_job is None)
        self.assertFalse(self.store.data["awaiting_draft"])
        self.assertIn("Got it", outcome.reply or "")
        self.assertEqual(outcome.manual_job.source, "manual")
        self.assertTrue(outcome.manual_job.title.startswith("We need a Python developer"))

    def test_inline_draft_is_parsed_and_does_not_wait(self) -> None:
        outcome = self.run_command("/draft " + DESC)
        self.assertIsNotNone(outcome.manual_job)
        self.assertFalse(self.store.data["awaiting_draft"])

    def test_inline_short_draft_does_not_wait(self) -> None:
        outcome = self.run_command("/draft too short")
        self.assertIsNone(outcome.manual_job)
        self.assertIn("at least a few sentences", outcome.reply or "")
        self.assertFalse(self.store.data["awaiting_draft"])

    def test_cancel_clears_awaiting(self) -> None:
        self.store.data["awaiting_draft"] = True
        outcome = self.run_command("/cancel")
        self.assertIn("Cancelled", outcome.reply or "")
        self.assertFalse(self.store.data["awaiting_draft"])

    def test_unrelated_text_is_not_handled(self) -> None:
        self.assertFalse(self.run_command("hello there").handled)
        self.assertFalse(self.run_command("").handled)
        self.assertFalse(handle_message({}, self.store, CONFIG).handled)


class ManualJobTests(unittest.TestCase):
    def test_url_only_is_refused(self) -> None:
        result = manual_job("https://jobs.test/1", utcnow())
        self.assertIsNone(result.job)
        self.assertIn("Paste the job text", result.error or "")

    def test_short_text_is_refused(self) -> None:
        result = manual_job("Tiny post", utcnow())
        self.assertIsNone(result.job)
        self.assertIn("at least a few sentences", result.error or "")

    def test_full_text_extracts_url_and_title(self) -> None:
        result = manual_job(DESC + "\nApply: https://jobs.test/1).", utcnow())
        self.assertIsNotNone(result.job)
        self.assertEqual(result.job.url, "https://jobs.test/1")
        self.assertTrue(result.job.title.startswith("We need a Python developer"))
        self.assertEqual(result.job.source, "manual")
        self.assertIn("Python developer", result.job.desc)

    def test_description_is_truncated(self) -> None:
        result = manual_job(DESC * 5, utcnow(), max_desc=100)
        self.assertIsNotNone(result.job)
        self.assertLessEqual(len(result.job.desc), 101)

    def test_empty_paste(self) -> None:
        result = manual_job("   ", utcnow())
        self.assertIsNone(result.job)
        self.assertEqual(result.error, "Empty paste.")

    def test_same_first_line_with_different_urls_has_distinct_fingerprints(self) -> None:
        first_line = "Python Developer Needed for Automation Project\n"
        first = manual_job(first_line + DESC + " https://jobs.test/a", utcnow()).job
        second = manual_job(first_line + DESC + " https://jobs.test/b", utcnow()).job
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        assert first is not None and second is not None
        self.assertNotEqual(first.fingerprint, second.fingerprint)
        self.assertNotEqual(first.id, second.id)

    def test_same_first_line_without_url_uses_full_text_identity(self) -> None:
        first_line = "Python Developer Needed for Automation Project\n"
        first = manual_job(first_line + DESC + " Focus on APIs.", utcnow()).job
        second = manual_job(first_line + DESC + " Focus on scraping.", utcnow()).job
        repeat = manual_job(first_line + DESC + " Focus on APIs.", utcnow()).job
        assert first is not None and second is not None and repeat is not None
        self.assertNotEqual(first.fingerprint, second.fingerprint)
        self.assertEqual(first.fingerprint, repeat.fingerprint)


if __name__ == "__main__":
    unittest.main()
