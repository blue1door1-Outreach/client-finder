"""Crash/kill acceptance tests: state is reloaded from disk after injected kills."""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

from finder.approvals import approve
from finder.config import load_config
from finder.handler import UpdateHandler
from finder.llm_types import LLMResult
from finder.models import DraftResult, FetchResult, Job, ScoreResult
from finder.notify import SendResult
from finder.pipeline import run_pipeline
from finder.process import RunContext
from finder.profile import load_profile
from finder.run_types import RunSummary
from finder.state import StateStore
from finder.stages import queue_jobs
from finder.telegram import TelegramClient
from finder.util import fingerprint, to_iso, utcnow

ROOT = Path(__file__).resolve().parents[1]
BASE = load_config(ROOT / "config.yaml", env={})
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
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
TOKEN = "123456:abcdefghijklmnopqrstuvwxyz"


class FakeLLM:
    def __init__(self, kill_on_first_call: bool = False) -> None:
        self.kill_on_first_call = kill_on_first_call
        self.calls = 0

    def complete_json(self, system: str, user: str, schema: Any, schema_name: str,
                      max_tokens: int, temperature: float) -> LLMResult:
        self.calls += 1
        if self.kill_on_first_call and self.calls == 1:
            raise SystemExit("killed during LLM call")
        if schema_name == "job_score":
            return LLMResult(True, data={"score": 8, "red_flags": [],
                                         "matched_fact_ids": ["F1"]}, tokens_used=100)
        return LLMResult(True, data={"proposal": VALID_TEXT, "used_fact_ids": ["F1"],
                                     "question": VALID_QUESTION}, tokens_used=200)


class RecordingNotifier:
    def __init__(self, kill_on_text: bool = False) -> None:
        self.cards: list[Any] = []
        self.texts: list[str] = []
        self.kill_on_text = kill_on_text

    def send_card(self, card: Any) -> SendResult:
        self.cards.append(card)
        return SendResult(True, len(self.cards))

    def send_text(self, text: str) -> SendResult:
        if self.kill_on_text:
            raise SystemExit("killed during text delivery")
        self.texts.append(text)
        return SendResult(True)


class KillOnOffsetSave(StateStore):
    """Simulates process death exactly at the poll offset save (save with no timestamp)."""

    def save(self, now: datetime | None = None) -> None:
        if now is None:
            raise SystemExit("killed before offset save")
        super().save(now)


class FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.status_code = 200
        self.payload = payload

    def json(self) -> dict[str, Any]:
        return self.payload


class FakeSession:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, json: dict[str, Any], timeout: int) -> Any:
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        return FakeResponse(self.responses.pop(0))


def live_config(tmp: str, **overrides: Any):
    values: dict[str, Any] = {
        "mode": "LIVE",
        "state_path": Path(tmp) / "state.json",
        "prefilter": replace(BASE.prefilter, min_desc_chars=100),
        "metrics": replace(BASE.metrics, digest_hour=23),
        "secrets": replace(BASE.secrets, llm_api_key="thk_live_test"),
        "sources": {"wwr": BASE.sources["wwr"]},
    }
    values.update(overrides)
    return replace(BASE, **values)


def static_fetcher(jobs: list[Job]):
    def fetch(source: Any, now: datetime, last: datetime | None, ua: str, cap: int) -> FetchResult:
        return FetchResult(jobs=list(jobs))
    return fetch


def make_job(title: str, url: str, email: str | None = "client@example.com") -> Job:
    fp = fingerprint(title, "Acme", url)
    desc = "Python automation and APIs. " + "Detailed requirements for this contract. " * 6
    return Job(id=fp[:16], source="wwr", title=title, desc=desc, url=url,
               fingerprint=fp, company="Acme", posted_at=to_iso(NOW), contact_email=email)


def valid_draft() -> DraftResult:
    return DraftResult(proposal=VALID_TEXT, used_fact_ids=["F1"], question=VALID_QUESTION)


def put_pending(store: StateStore, item: Job, now: datetime = NOW) -> None:
    store.put_pending(item.to_dict(), valid_draft().to_dict(), ScoreResult(8).to_dict(), now=now)
    store.pending[item.id]["tg_message_id"] = 77
    store.save(now)


class CrashRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_kill_inside_card_send_never_duplicates_and_approval_still_works(self) -> None:
        config = live_config(self.temp.name)
        item = make_job("Python Automation", "https://jobs.test/1")
        fetcher = {"wwr": static_fetcher([item])}
        store = StateStore(self.path, NOW)

        def killed_card(card: Any) -> SendResult:
            notifier.cards.append(card)
            raise SystemExit("killed after Telegram accepted the card")

        notifier = RecordingNotifier()
        notifier.send_card = killed_card  # type: ignore[method-assign]
        with self.assertRaises(SystemExit):
            run_pipeline(config, PROFILE, store, notifier, FakeLLM(), fetcher, now=NOW)
        self.assertEqual(len(notifier.cards), 1)

        reloaded = StateStore(self.path, NOW + timedelta(minutes=61))
        self.assertIn(item.fingerprint, reloaded.seen)
        self.assertEqual(reloaded.pending[item.id]["status"], "sending")
        self.assertIsNone(reloaded.pending[item.id]["tg_message_id"])

        second = RecordingNotifier()
        summary = run_pipeline(config, PROFILE, reloaded, second, FakeLLM(), fetcher,
                               now=NOW + timedelta(minutes=61))
        self.assertEqual(summary.cards, 0)
        self.assertEqual(second.cards, [])
        self.assertEqual(len(second.texts), 0)

        outcome = approve(item.id, reloaded, config, PROFILE, second, NOW + timedelta(minutes=62))
        self.assertEqual(outcome.answer, "Approved; copy-ready sent.")
        self.assertIn("COPY-READY PROPOSAL", outcome.delivered or "")
        self.assertEqual(second.texts, [outcome.delivered])
        self.assertNotIn(item.id, reloaded.pending)
        self.assertIn(item.id, reloaded.handled)
        self.assertEqual(reloaded.data["approval_outbox"], {})
        again = approve(item.id, reloaded, config, PROFILE, second, NOW + timedelta(minutes=63))
        self.assertEqual(again.answer, "Already handled.")
        self.assertEqual(len(second.texts), 1)

    def test_live_draft_cap_survives_kill_without_duplicate_cards(self) -> None:
        config = live_config(self.temp.name, max_drafts_per_run=2)
        jobs = [make_job(f"Python Automation {index}", f"https://jobs.test/{index}")
                for index in range(4)]
        fetcher = {"wwr": static_fetcher(jobs)}
        store = StateStore(self.path, NOW)
        notifier = RecordingNotifier()
        original = notifier.send_card
        calls = {"count": 0}

        def kill_after_first(card: Any) -> SendResult:
            result = original(card)
            calls["count"] += 1
            if calls["count"] == 1:
                raise SystemExit("killed after first card")
            return result

        notifier.send_card = kill_after_first  # type: ignore[method-assign]
        with self.assertRaises(SystemExit):
            run_pipeline(config, PROFILE, store, notifier, FakeLLM(), fetcher, now=NOW)
        first_ids = [card.job_id for card in notifier.cards]
        self.assertEqual(len(first_ids), 1)

        reloaded = StateStore(self.path, NOW + timedelta(minutes=61))
        second = RecordingNotifier()
        summary = run_pipeline(config, PROFILE, reloaded, second, FakeLLM(), fetcher,
                               now=NOW + timedelta(minutes=61))
        second_ids = [card.job_id for card in second.cards]
        self.assertEqual(summary.cards, 2)
        self.assertEqual(len(second_ids), 2)
        self.assertNotIn(first_ids[0], second_ids)
        self.assertEqual(len(set(first_ids + second_ids)), 3)
        self.assertEqual(len(reloaded.pending), 3)
        self.assertEqual(len(reloaded.seen), 3)
        self.assertEqual(reloaded.pending[first_ids[0]]["status"], "sending")

    def test_kill_after_approval_persisted_before_delivery_is_recovered(self) -> None:
        config = live_config(self.temp.name)
        item = make_job("Python Automation", "https://jobs.test/1")
        store = StateStore(self.path, NOW)
        put_pending(store, item)
        first = RecordingNotifier(kill_on_text=True)
        with self.assertRaises(SystemExit):
            approve(item.id, store, config, PROFILE, first, NOW)
        self.assertEqual(first.texts, [])

        reloaded = StateStore(self.path, NOW + timedelta(hours=1))
        self.assertNotIn(item.id, reloaded.pending)
        self.assertIn(item.id, reloaded.handled)
        self.assertEqual(reloaded.data["approval_outbox"][item.id]["status"], "fallback")
        self.assertIn("COPY-READY PROPOSAL", reloaded.data["approval_outbox"][item.id]["body"])

        second = RecordingNotifier()
        summary = run_pipeline(config, PROFILE, reloaded, second, FakeLLM(),
                               {"wwr": static_fetcher([])}, now=NOW + timedelta(hours=1))
        self.assertEqual(summary.errors, [])
        bodies = [text for text in second.texts if "COPY-READY PROPOSAL" in text]
        self.assertEqual(len(bodies), 1)
        self.assertEqual(reloaded.data["approval_outbox"], {})
        self.assertEqual(reloaded.daily(NOW)["approved"], 1)
        self.assertEqual(reloaded.daily(NOW + timedelta(hours=1))["approved"], 1)
        recent = reloaded.data["metrics"]["recent_decisions"]
        self.assertEqual([item["status"] for item in recent].count("approved"), 1)

        again = approve(item.id, reloaded, config, PROFILE, second, NOW + timedelta(hours=1))
        self.assertEqual(again.answer, "Already handled.")
        self.assertEqual(len([t for t in second.texts if "COPY-READY PROPOSAL" in t]), 1)

    def test_kill_during_email_attempt_delivers_copy_ready_without_repeating_email(self) -> None:
        config = live_config(
            self.temp.name,
            email=replace(BASE.email, enabled=True),
            secrets=replace(BASE.secrets, llm_api_key="thk_live_test",
                            smtp_user="me@gmail.com", smtp_password="app-pass"),
        )
        item = make_job("Python Automation", "https://jobs.test/1")
        store = StateStore(self.path, NOW)
        put_pending(store, item)
        first = RecordingNotifier()
        with patch("finder.outbox.submit_pending", side_effect=SystemExit("killed in SMTP")) as send:
            with self.assertRaises(SystemExit):
                approve(item.id, store, config, PROFILE, first, NOW)
        self.assertEqual(send.call_count, 1)

        reloaded = StateStore(self.path, NOW + timedelta(minutes=5))
        self.assertEqual(reloaded.data["approval_outbox"][item.id]["status"], "emailing")
        self.assertNotIn(item.id, reloaded.pending)
        self.assertIn(item.id, reloaded.handled)

        second = RecordingNotifier()
        with patch("finder.outbox.submit_pending",
                   side_effect=AssertionError("email must not be retried")) as retry:
            outcome = approve(item.id, reloaded, config, PROFILE, second, NOW + timedelta(minutes=5))
        self.assertEqual(retry.call_count, 0)
        self.assertEqual(outcome.answer, "Approved; copy-ready sent.")
        self.assertTrue(outcome.fallback)
        body = outcome.delivered or ""
        self.assertIn("COPY-READY PROPOSAL", body)
        self.assertIn("interrupted and was not retried", body)
        self.assertEqual(second.texts, [body])
        self.assertEqual(reloaded.data["approval_outbox"], {})
        again = approve(item.id, reloaded, config, PROFILE, second, NOW + timedelta(minutes=6))
        self.assertEqual(again.answer, "Already handled.")
        self.assertEqual(second.texts, [body])

    def test_kill_while_draining_llm_queue_neither_loses_nor_duplicates_jobs(self) -> None:
        config = live_config(self.temp.name)
        jobs = [make_job(f"Python Automation {index}", f"https://jobs.test/{index}")
                for index in range(3)]
        bootstrap = StateStore(self.path, NOW)
        self.assertEqual(queue_jobs(bootstrap, jobs, NOW), 3)
        fetcher = {"wwr": static_fetcher([])}

        reloaded = StateStore(self.path, NOW)
        with self.assertRaises(SystemExit):
            run_pipeline(config, PROFILE, reloaded, RecordingNotifier(), FakeLLM(True),
                         fetcher, now=NOW)
        after_llm_kill = StateStore(self.path, NOW)
        self.assertEqual(len(after_llm_kill.data["llm_queue"]), 3)
        self.assertEqual(after_llm_kill.pending, {})

        first = RecordingNotifier()
        original = first.send_card
        calls = {"count": 0}

        def kill_first_card(card: Any) -> SendResult:
            result = original(card)
            calls["count"] += 1
            if calls["count"] == 1:
                raise SystemExit("killed after first queued card")
            return result

        first.send_card = kill_first_card  # type: ignore[method-assign]
        with self.assertRaises(SystemExit):
            run_pipeline(config, PROFILE, StateStore(self.path, NOW), first, FakeLLM(),
                         fetcher, now=NOW + timedelta(minutes=1))
        self.assertEqual(len(first.cards), 1)
        after_card_kill = StateStore(self.path, NOW)
        self.assertEqual(len(after_card_kill.data["llm_queue"]), 3)
        self.assertEqual(list(after_card_kill.pending), [jobs[0].id])

        second = RecordingNotifier()
        summary = run_pipeline(config, PROFILE, StateStore(self.path, NOW), second, FakeLLM(),
                               fetcher, now=NOW + timedelta(minutes=2))
        self.assertEqual(summary.cards, 2)
        self.assertEqual(second.cards and [card.job_id for card in second.cards],
                         [jobs[1].id, jobs[2].id])
        final = StateStore(self.path, NOW)
        self.assertEqual(final.data["llm_queue"], [])
        self.assertEqual(set(final.pending), {item.id for item in jobs})
        all_cards = [card.job_id for card in first.cards + second.cards]
        self.assertEqual(all_cards, [item.id for item in jobs])

    def test_poll_kill_before_offset_save_makes_redelivered_approve_idempotent(self) -> None:
        config = live_config(self.temp.name)
        item = make_job("Python Automation", "https://jobs.test/1")
        bootstrap = StateStore(self.path, NOW)
        put_pending(bootstrap, item)
        update = {
            "update_id": 501,
            "callback_query": {"id": "cb1", "from": {"id": 42},
                               "message": {"chat": {"id": 42}}, "data": "ap:" + item.id},
        }
        notifier = RecordingNotifier()
        responses = [{"ok": True, "result": [update]}, {"ok": True, "result": True}]
        client = TelegramClient(TOKEN, 42, config.telegram, session=FakeSession(responses),
                                sleep=lambda _seconds: None)
        store = KillOnOffsetSave(self.path, NOW)
        ctx = RunContext(config, PROFILE, store, notifier, FakeLLM(), NOW, RunSummary("LIVE"),
                         lambda: False)
        deadline = utcnow() + timedelta(minutes=5)
        with self.assertRaises(SystemExit):
            client.poll(store, UpdateHandler(ctx, client).handle, deadline)
        self.assertEqual(len(notifier.texts), 1)
        self.assertIn("COPY-READY PROPOSAL", notifier.texts[0])

        reloaded = StateStore(self.path, NOW)
        self.assertEqual(reloaded.data["tg_offset"], 0)
        self.assertNotIn(item.id, reloaded.pending)
        self.assertIn(item.id, reloaded.handled)
        self.assertEqual(reloaded.data["approval_outbox"], {})

        second = RecordingNotifier()
        retry_responses = [{"ok": True, "result": [update]}, {"ok": True, "result": True}]
        retry_session = FakeSession(retry_responses)
        retry_client = TelegramClient(TOKEN, 42, config.telegram, session=retry_session,
                                      sleep=lambda _seconds: None)
        ctx2 = RunContext(config, PROFILE, reloaded, second, FakeLLM(), NOW + timedelta(minutes=1),
                          RunSummary("LIVE"), lambda: False)
        offset, error = retry_client.poll(reloaded, UpdateHandler(ctx2, retry_client).handle,
                                          utcnow() + timedelta(minutes=5))
        self.assertEqual(error, None)
        self.assertEqual(offset, 0)
        self.assertEqual(reloaded.data["tg_offset"], 502)
        self.assertEqual(second.texts, [])
        self.assertEqual(second.cards, [])
        answers = [call["json"] for call in retry_session.calls if "answerCallbackQuery" in call["url"]]
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["text"], "Already handled.")


if __name__ == "__main__":
    unittest.main()
