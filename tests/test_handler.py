import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from finder.config import load_config
from finder.handler import UpdateHandler
from finder.llm_types import LLMResult
from finder.models import DraftResult, Job, ScoreResult
from finder.notify import SendResult
from finder.process import RunContext
from finder.profile import load_profile
from finder.run_types import RunSummary
from finder.state import StateStore
from finder.telegram import TelegramResult
from finder.util import fingerprint

ROOT = Path(__file__).resolve().parents[1]
BASE = load_config(ROOT / "config.yaml", env={})
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
DESC = ("We need a Python developer to build a small automation for our reporting team. "
        "The work includes cleaning CSV files, calling a REST API, and writing a short runbook. "
        "Please share relevant examples and your availability.")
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
QUESTION = "What does your current process look like?"


class FakeLLM:
    def __init__(self, score: int = 8, notices: list[str] | None = None) -> None:
        self.score = score
        self.calls = 0
        self.notices = list(notices or [])

    def complete_json(self, system: str, user: str, schema: Any, schema_name: str,
                      max_tokens: int, temperature: float) -> LLMResult:
        self.calls += 1
        if schema_name == "job_score":
            return LLMResult(True, data={"score": self.score, "red_flags": [],
                                         "matched_fact_ids": []}, tokens_used=10,
                             notices=list(self.notices))
        return LLMResult(True, data={"proposal": VALID_TEXT, "used_fact_ids": ["F1"],
                                     "question": QUESTION}, tokens_used=20,
                         notices=list(self.notices))


class FakeNotifier:
    def __init__(self) -> None:
        self.cards: list[Any] = []
        self.texts: list[str] = []

    def send_card(self, card: Any) -> SendResult:
        self.cards.append(card)
        return SendResult(True, len(self.cards))

    def send_text(self, text: str) -> SendResult:
        self.texts.append(text)
        return SendResult(True)

    def edit_card(self, message_id: Any, card: Any) -> SendResult:
        return SendResult(True, message_id)


class FakeTelegram:
    def __init__(self) -> None:
        self.answers: list[tuple[str, str | None]] = []

    def answer_callback(self, callback_id: str, text: str | None = None) -> TelegramResult:
        self.answers.append((callback_id, text))
        return TelegramResult(True, True)


def message(text: str) -> dict[str, Any]:
    return {"message": {"from": {"id": 42}, "chat": {"id": 42}, "text": text}}


def callback(data: str) -> dict[str, Any]:
    return {"callback_query": {"id": "cb1", "from": {"id": 42},
                               "message": {"chat": {"id": 42}}, "data": data}}


def job_obj() -> Job:
    fp = fingerprint("Python automation", "Acme", "https://jobs.test/1")
    return Job(id=fp[:16], source="wwr", title="Python automation",
               desc="Build automation.", url="https://jobs.test/1", fingerprint=fp,
               company="Acme", contact_email="client@example.com")


class HandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        config = replace(BASE, mode="LIVE", state_path=Path(self.temp.name) / "state.json",
                         secrets=replace(BASE.secrets, llm_api_key="thk_live_test"))
        self.store = StateStore(config.state_path, NOW)
        self.notifier = FakeNotifier()
        self.telegram = FakeTelegram()
        self.summary = RunSummary("LIVE")
        ctx = RunContext(config, PROFILE, self.store, self.notifier, FakeLLM(),
                         NOW, self.summary, lambda: False)
        self.handler = UpdateHandler(ctx, self.telegram)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def pending(self) -> None:
        self.store.put_pending(job_obj().to_dict(),
                               DraftResult(proposal="I can help. Which step first?",
                                           used_fact_ids=[]).to_dict(),
                               ScoreResult(8).to_dict(), now=NOW)
        self.store.pending[job_obj().id]["tg_message_id"] = 77

    def test_approve_callback_is_idempotent(self) -> None:
        self.pending()
        self.handler.handle(callback("ap:" + job_obj().id))
        self.assertEqual(self.telegram.answers[0][1], "Approved; copy-ready sent.")
        self.assertEqual(len(self.store.pending), 0)
        self.assertTrue(any("COPY-READY PROPOSAL" in text for text in self.notifier.texts))
        self.handler.handle(callback("ap:" + job_obj().id))
        self.assertEqual(self.telegram.answers[1][1], "Already handled.")

    def test_reject_callback(self) -> None:
        self.pending()
        self.handler.handle(callback("rj:" + job_obj().id))
        self.assertEqual(self.telegram.answers[0][1], "Rejected.")
        self.assertEqual(len(self.store.pending), 0)

    def test_regenerate_callback_accounts_tokens_and_notices(self) -> None:
        self.pending()
        self.handler.ctx.llm = FakeLLM(notices=["llm_429"])
        self.handler.handle(callback("rg:" + job_obj().id))
        self.assertEqual(self.telegram.answers[0][1], "Regenerated.")
        self.assertEqual(self.store.daily(NOW)["tokens"], 20)
        self.assertEqual(self.handler.ctx.summary.token_total, 20)
        self.assertEqual(self.handler.ctx.summary.notices, ["llm_429"])
        reloaded = StateStore(self.handler.ctx.config.state_path, NOW)
        self.assertEqual(reloaded.daily(NOW)["tokens"], 20)

    def test_manual_paste_skips_poisoned_contact_email(self) -> None:
        text = (DESC + " Contact noreply@acme.test or hiring@acme.test for details. "
                "Budget and timeline are flexible.")
        self.handler.handle(message("/draft " + text))
        self.assertEqual(len(self.notifier.cards), 1)
        plain = self.notifier.cards[0].plain
        self.assertIn("Recipient: hiring@acme.test", plain)
        self.assertNotIn("noreply@acme.test", plain)
        pending = next(iter(self.store.pending.values()))
        self.assertEqual(pending["job"]["contact_email"], "hiring@acme.test")

    def test_unknown_callback_is_answered(self) -> None:
        self.handler.handle(callback("bad:data"))
        self.assertEqual(self.telegram.answers[0][1], "Unknown action.")

    def test_manual_paste_is_scored_and_queued_for_approval(self) -> None:
        self.handler.handle(message("/draft"))
        self.assertIn("next message", self.notifier.texts[0])
        self.handler.handle(message(DESC))
        self.assertEqual(len(self.notifier.cards), 1)
        self.assertEqual(len(self.store.pending), 1)
        pending = next(iter(self.store.pending.values()))
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["job"]["source"], "manual")

    def test_below_threshold_manual_job_gets_no_card(self) -> None:
        self.handler.ctx.llm = FakeLLM(score=2)
        self.handler.handle(message("/draft " + DESC))
        self.assertEqual(self.notifier.cards, [])
        self.assertTrue(any("not sent as a card" in text for text in self.notifier.texts))

    def test_manual_redelivery_does_not_duplicate_card(self) -> None:
        self.handler.handle(message("/draft " + DESC))
        self.assertEqual(len(self.notifier.cards), 1)
        first = next(iter(self.store.pending))
        self.handler.handle(message("/draft " + DESC))
        self.assertEqual(len(self.notifier.cards), 1)
        self.assertEqual(list(self.store.pending), [first])
        self.assertTrue(any("already processed" in text for text in self.notifier.texts))

    def test_two_manual_jobs_with_same_title_get_distinct_cards(self) -> None:
        prefix = "Python Developer Needed\n"
        self.handler.handle(message("/draft " + prefix + DESC + " https://jobs.test/a"))
        self.handler.handle(message("/draft " + prefix + DESC + " https://jobs.test/b"))
        self.assertEqual(len(self.notifier.cards), 2)
        self.assertEqual(len(self.store.pending), 2)
        self.assertEqual(len(set(self.store.pending)), 2)

    def test_unhandled_text_is_ignored(self) -> None:
        self.handler.handle(message("hello"))
        self.assertEqual(self.notifier.texts, [])
        self.assertEqual(self.telegram.answers, [])


if __name__ == "__main__":
    unittest.main()
