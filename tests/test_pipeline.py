import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from finder.config import load_config
from finder.llm_types import LLMResult
from finder.models import FetchResult, Job
from finder.notify import SendResult
from finder.pipeline import run_pipeline
from finder.profile import load_profile
from finder.settings import Secrets
from finder.sources import remoteok, remotive, wwr
from finder.state import StateStore
from finder.util import fingerprint, to_iso

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
BASE = load_config(ROOT / "config.yaml", env={})
PROFILE = load_profile(FIXTURES / "profile.yaml")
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


def make_config(tmp: str, **overrides: Any):
    values: dict[str, Any] = {
        "state_path": Path(tmp) / "state.json",
        "prefilter": replace(BASE.prefilter, min_desc_chars=100),
        "secrets": replace(BASE.secrets, llm_api_key="thk_live_test"),
    }
    values.update(overrides)
    return replace(BASE, **values)


def source_config(name: str):
    return {name: BASE.sources[name]}


def static_fetcher(jobs: list[Job], error: str | None = None, calls: list[str] | None = None):
    def fetch(source: Any, now: datetime, last: datetime | None, ua: str, cap: int) -> FetchResult:
        if calls is not None:
            calls.append(source.name)
        return FetchResult(jobs=list(jobs), error=error)
    return fetch


def fixture_fetchers() -> dict[str, Any]:
    return {
        "wwr": static_fetcher(wwr.parse_feed((FIXTURES / "wwr.xml").read_bytes(), NOW, "wwr", 6000)),
        "remoteok": static_fetcher(remoteok.parse_json(
            (FIXTURES / "remoteok.json").read_bytes(), NOW, "remoteok", 6000)),
        "remotive": static_fetcher(remotive.parse_remotive(
            (FIXTURES / "remotive.json").read_bytes(), NOW, "remotive", 6000)),
    }


def job(title: str, company: str = "Acme", url: str = "https://jobs.test/1",
        source: str = "wwr", posted: datetime | None = None) -> Job:
    fp = fingerprint(title, company, url)
    desc = "Python automation and APIs. " + "Detailed requirements for this contract. " * 6
    return Job(id=fp[:16], source=source, title=title, desc=desc, url=url,
               fingerprint=fp, company=company,
               posted_at=to_iso(posted or NOW))


class FakeLLM:
    def __init__(self, score: int = 8, exhausted: bool = False) -> None:
        self.score = score
        self.exhausted = exhausted
        self.calls: list[str] = []

    def complete_json(self, system: str, user: str, schema: Any, schema_name: str,
                      max_tokens: int, temperature: float) -> LLMResult:
        self.calls.append(schema_name)
        if self.exhausted:
            return LLMResult(False, error="tokens per day exceeded", exhausted=True,
                             notices=["llm_429"])
        if schema_name == "job_score":
            return LLMResult(True, data={"score": self.score, "red_flags": [],
                                         "matched_fact_ids": ["F1"]}, tokens_used=100)
        return LLMResult(True, data={"proposal": VALID_TEXT, "used_fact_ids": ["F1"],
                                     "question": VALID_QUESTION}, tokens_used=200)


class FakeNotifier:
    def __init__(self, card_ok: bool = True, store: Any = None) -> None:
        self.card_ok = card_ok
        self.store = store
        self.cards: list[Any] = []
        self.texts: list[str] = []
        self.pending_statuses: list[Any] = []
        self.next_id = 0

    def send_card(self, card: Any) -> SendResult:
        self.cards.append(card)
        if self.store is not None:
            pending = next(iter(self.store.pending.values()), {})
            self.pending_statuses.append(pending.get("status"))
        if not self.card_ok:
            return SendResult(False, error="bot blocked")
        self.next_id += 1
        return SendResult(True, self.next_id)

    def send_text(self, text: str) -> SendResult:
        self.texts.append(text)
        return SendResult(True)

    def edit_card(self, message_id: Any, card: Any) -> SendResult:
        return SendResult(True, message_id)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = StateStore(Path(self.temp.name) / "state.json", NOW)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_fixtures(self, config: Any, llm: FakeLLM, notifier: FakeNotifier,
                     now: datetime = NOW):
        return run_pipeline(config, PROFILE, self.store, notifier, llm,
                            fixture_fetchers(), now=now)

    def test_dry_run_fixtures_prints_limited_cards_and_metrics(self) -> None:
        config = make_config(self.temp.name)
        notifier = FakeNotifier()
        llm = FakeLLM()
        summary = self.run_fixtures(config, llm, notifier)
        self.assertEqual(summary.fetched, 6)
        self.assertEqual(summary.deduped, 6)
        self.assertEqual(summary.kept, 5)
        self.assertEqual(summary.cards, 3)
        self.assertEqual(summary.validated, 3)
        self.assertEqual(len(notifier.cards), 3)
        self.assertEqual(len(self.store.pending), 0)
        daily = self.store.daily(NOW)
        self.assertEqual(daily["fetched"], 6)
        self.assertEqual(daily["prefiltered"], 5)
        self.assertEqual(daily["sent"], 3)
        self.assertEqual(daily["validated"], 3)
        self.assertEqual(daily["tokens"], 900)
        self.assertEqual(summary.token_total, 900)
        self.assertEqual(len(self.store.seen), 4)
        self.assertTrue(any("Client Finder digest" in text for text in notifier.texts))
        self.assertIsNotNone(self.store.data["last_digest"])
        run_log = Path(self.temp.name) / "runs.jsonl"
        self.assertEqual(json.loads(run_log.read_text(encoding="utf-8"))["cards"], 3)

    def test_seed_marks_everything_seen_and_sends_nothing(self) -> None:
        config = make_config(self.temp.name, mode="SEED")
        notifier = FakeNotifier()
        llm = FakeLLM()
        summary = self.run_fixtures(config, llm, notifier)
        self.assertEqual(summary.fetched, 6)
        self.assertEqual(summary.cards, 0)
        self.assertEqual(len(self.store.seen), 6)
        self.assertEqual(self.store.daily(NOW)["seeded"], 6)
        self.assertEqual(llm.calls, [])
        self.assertEqual(notifier.cards, [])
        self.assertEqual(notifier.texts, [])
        self.assertIsNone(self.store.data["last_digest"])

    def test_second_run_dedupes_and_processes_remaining(self) -> None:
        config = make_config(self.temp.name, max_drafts_per_run=2)
        notifier = FakeNotifier()
        first = self.run_fixtures(config, FakeLLM(), notifier)
        self.assertEqual(first.cards, 2)
        second = self.run_fixtures(config, FakeLLM(), notifier, NOW + timedelta(minutes=61))
        self.assertEqual(second.fetched, 4)
        self.assertEqual(second.deduped, 2)
        self.assertEqual(second.cards, 2)
        self.assertEqual(len(notifier.cards), 4)
        self.assertEqual(len(self.store.pending), 0)

    def test_cross_board_duplicate_is_processed_once(self) -> None:
        first = job("Python Automation", url="https://wwr.test/1")
        second = job("Python Automation", url="https://remoteok.test/2", source="remoteok")
        config = make_config(self.temp.name, sources=source_config("wwr"))
        fetcher = static_fetcher([first, second])
        notifier = FakeNotifier()
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": fetcher}, now=NOW)
        self.assertEqual(summary.fetched, 2)
        self.assertEqual(summary.deduped, 1)
        self.assertEqual(summary.cards, 1)
        self.assertEqual(fingerprint(first.title, first.company, first.url), first.fingerprint)
        self.assertIn(first.fingerprint, self.store.seen)

    def test_dry_run_console_prints_a_real_card(self) -> None:
        import io
        from contextlib import redirect_stdout
        from finder.notify import ConsoleNotifier

        config = make_config(self.temp.name, sources=source_config("wwr"))
        output = io.StringIO()
        with redirect_stdout(output):
            summary = run_pipeline(config, PROFILE, self.store, ConsoleNotifier(),
                                   FakeLLM(), {"wwr": static_fetcher([job("Python Automation")])},
                                   now=NOW)
        self.assertEqual(summary.cards, 1)
        self.assertIn("Python Automation", output.getvalue())
        self.assertIn("Score: 8/10", output.getvalue())
        self.assertIn("Source: We Work Remotely", output.getvalue())

    def test_seed_console_prints_nothing(self) -> None:
        import io
        from contextlib import redirect_stdout
        from finder.notify import ConsoleNotifier

        config = make_config(self.temp.name, mode="SEED", sources=source_config("wwr"))
        output = io.StringIO()
        with redirect_stdout(output):
            run_pipeline(config, PROFILE, self.store, ConsoleNotifier(), FakeLLM(),
                         {"wwr": static_fetcher([job("Python Automation")])}, now=NOW)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(len(self.store.seen), 1)

    def test_source_failure_backoff_and_alert_after_three(self) -> None:
        config = make_config(self.temp.name, sources=source_config("wwr"))
        fetcher = static_fetcher([], error="HTTP 403")
        notifier = FakeNotifier()
        for offset, expected in ((0, 1), (10, 1), (61, 2), (122, 3)):
            now = NOW + timedelta(minutes=offset)
            summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                                   {"wwr": fetcher}, now=now)
            self.assertEqual(self.store.source_health["wwr"]["fail_streak"], expected)
        self.assertIn("source_fail:wwr", summary.alerts)
        self.assertGreaterEqual(summary.seconds, 0)
        self.assertEqual(summary.fetched, 0)

    def test_blocked_contact_is_cleared_from_card_and_pending(self) -> None:
        config = make_config(self.temp.name, mode="LIVE", sources=source_config("wwr"))
        item = job("Python Automation")
        item.contact_email = "noreply@acme.test"
        notifier = FakeNotifier(store=self.store)
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": static_fetcher([item])}, now=NOW)
        self.assertEqual(summary.cards, 1)
        plain = notifier.cards[0].plain
        self.assertIn("Recipient: none (copy-ready)", plain)
        self.assertNotIn("noreply@acme.test", plain)
        pending = next(iter(self.store.pending.values()))
        self.assertIsNone(pending["job"]["contact_email"])

    def test_failing_source_does_not_stop_healthy_source_in_same_run(self) -> None:
        config = make_config(self.temp.name, sources={
            "wwr": BASE.sources["wwr"], "remoteok": BASE.sources["remoteok"],
        })
        failed = static_fetcher([], error="HTTP 403")
        good_job = job("Python Automation", url="https://remoteok.test/1", source="remoteok")
        notifier = FakeNotifier()
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": failed, "remoteok": static_fetcher([good_job])},
                               now=NOW)
        self.assertEqual(summary.fetched, 1)
        self.assertEqual(summary.cards, 1)
        self.assertEqual(len(notifier.cards), 1)
        self.assertEqual(self.store.source_health["wwr"]["fail_streak"], 1)
        self.assertEqual(self.store.source_health["remoteok"]["success_streak"], 1)
        self.assertTrue(any(error.startswith("wwr: HTTP 403") for error in summary.errors))

    def test_missing_llm_key_queues_once_and_alerts(self) -> None:
        config = make_config(self.temp.name, sources=source_config("wwr"),
                             secrets=Secrets())
        fetcher = static_fetcher([job("Python Automation")])
        notifier = FakeNotifier()
        llm = FakeLLM()
        summary = run_pipeline(config, PROFILE, self.store, notifier, llm,
                               {"wwr": fetcher}, now=NOW)
        self.assertTrue(summary.llm_exhausted)
        self.assertEqual(summary.queued, 1)
        self.assertEqual(summary.cards, 0)
        self.assertEqual(len(self.store.data["llm_queue"]), 1)
        self.assertEqual(llm.calls, [])
        self.assertIn("llm_unavailable", summary.alerts)
        second = run_pipeline(config, PROFILE, self.store, notifier, llm,
                              {"wwr": fetcher}, now=NOW)
        self.assertEqual(len(self.store.data["llm_queue"]), 1)
        self.assertEqual(second.queued, 0)
        self.assertEqual(second.alerts, [])

    def test_exhausted_llm_queues_rest_then_recovers(self) -> None:
        jobs = [job("Python Automation A", url="https://jobs.test/a"),
                job("Python Automation B", url="https://jobs.test/b"),
                job("Python Automation C", url="https://jobs.test/c")]
        config = make_config(self.temp.name, sources=source_config("wwr"))
        fetcher = static_fetcher(jobs)
        notifier = FakeNotifier()
        first = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(exhausted=True),
                             {"wwr": fetcher}, now=NOW)
        self.assertEqual(first.queued, 3)
        self.assertEqual(first.cards, 0)
        self.assertEqual(len(self.store.data["llm_queue"]), 3)
        self.assertEqual(self.store.daily(NOW)["llm_429"], 1)
        second = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                              {"wwr": fetcher}, now=NOW + timedelta(minutes=61))
        self.assertEqual(second.cards, 3)
        self.assertEqual(self.store.data["llm_queue"], [])
        self.assertEqual(len(notifier.cards), 3)

    def test_live_marks_sending_then_pending_and_never_resends(self) -> None:
        config = make_config(self.temp.name, mode="LIVE", sources=source_config("wwr"))
        fetcher = static_fetcher([job("Python Automation")])
        notifier = FakeNotifier(store=self.store)
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": fetcher}, now=NOW)
        self.assertEqual(summary.cards, 1)
        self.assertEqual(notifier.pending_statuses, ["sending"])
        pending = next(iter(self.store.pending.values()))
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["tg_message_id"], 1)
        second = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                              {"wwr": fetcher}, now=NOW + timedelta(minutes=61))
        self.assertEqual(second.cards, 0)
        self.assertEqual(len(notifier.cards), 1)
        self.assertEqual(len(self.store.pending), 1)

    def test_live_send_failure_stops_batch_instead_of_burning_all_jobs(self) -> None:
        jobs = [job("Python Automation A", url="https://jobs.test/a"),
                job("Python Automation B", url="https://jobs.test/b")]
        config = make_config(self.temp.name, mode="LIVE", sources=source_config("wwr"))
        notifier = FakeNotifier(card_ok=False, store=self.store)
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": static_fetcher(jobs)}, now=NOW)
        self.assertEqual(summary.cards, 0)
        self.assertEqual(len(notifier.cards), 1)
        self.assertEqual(len(self.store.pending), 1)
        self.assertEqual(len(self.store.seen), 1)

    def test_live_sends_at_most_max_drafts_per_run(self) -> None:
        jobs = [job(f"Python Automation {index}", url=f"https://jobs.test/{index}")
                for index in range(4)]
        config = make_config(self.temp.name, mode="LIVE", sources=source_config("wwr"),
                             max_drafts_per_run=2)
        notifier = FakeNotifier(store=self.store)
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": static_fetcher(jobs)}, now=NOW)
        self.assertEqual(summary.cards, 2)
        self.assertEqual(len(notifier.cards), 2)
        self.assertEqual(len(self.store.pending), 2)
        self.assertEqual(len(self.store.seen), 2)

    def test_live_send_failure_is_not_retried_automatically(self) -> None:
        config = make_config(self.temp.name, mode="LIVE", sources=source_config("wwr"))
        fetcher = static_fetcher([job("Python Automation")])
        notifier = FakeNotifier(card_ok=False, store=self.store)
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": fetcher}, now=NOW)
        self.assertEqual(summary.cards, 0)
        pending = next(iter(self.store.pending.values()))
        self.assertEqual(pending["status"], "send_failed")
        self.assertEqual(self.store.daily(NOW)["send_failed"], 1)
        second = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                              {"wwr": fetcher}, now=NOW + timedelta(minutes=61))
        self.assertEqual(second.cards, 0)
        self.assertEqual(len(notifier.cards), 1)
        self.assertEqual(len(self.store.pending), 1)

    def test_empty_source_alert_after_three_healthy_runs(self) -> None:
        config = make_config(self.temp.name, sources=source_config("wwr"))
        notifier = FakeNotifier()
        summary = None
        for offset in (0, 61, 122):
            summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                                   {"wwr": static_fetcher([])},
                                   now=NOW + timedelta(minutes=offset))
        self.assertIsNotNone(summary)
        self.assertIn("source_empty:wwr", summary.alerts)
        self.assertEqual(self.store.source_health["wwr"]["empty_streak"], 3)

    def test_deadline_stops_cleanly_after_current_job(self) -> None:
        from unittest.mock import patch

        jobs = [job("Python Automation A", url="https://jobs.test/a"),
                job("Python Automation B", url="https://jobs.test/b"),
                job("Python Automation C", url="https://jobs.test/c")]
        config = make_config(self.temp.name, sources=source_config("wwr"),
                             max_drafts_per_run=3)
        notifier = FakeNotifier()
        with patch("finder.pipeline.time.monotonic",
                   side_effect=[0.0, 0.1, 0.2, 0.3, 999.0, 999.0]):
            summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                                   {"wwr": static_fetcher(jobs)}, now=NOW)
        self.assertEqual(summary.cards, 1)
        self.assertTrue(any("deadline" in error for error in summary.errors))
        self.assertEqual(len(self.store.seen), 1)

    def test_paused_run_does_not_fetch(self) -> None:
        calls: list[str] = []
        config = make_config(self.temp.name, sources=source_config("wwr"))
        self.store.data["paused"] = True
        notifier = FakeNotifier()
        summary = run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(),
                               {"wwr": static_fetcher([job("Python Automation")], calls=calls)},
                               now=NOW)
        self.assertEqual(calls, [])
        self.assertEqual(summary.fetched, 0)
        self.assertEqual(notifier.cards, [])

    def test_digest_is_sent_once_per_local_day(self) -> None:
        config = make_config(self.temp.name, sources=source_config("wwr"))
        fetcher = static_fetcher([job("Python Automation")])
        notifier = FakeNotifier()
        run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(), {"wwr": fetcher}, now=NOW)
        run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(), {"wwr": fetcher},
                     now=NOW + timedelta(minutes=61))
        digests = [text for text in notifier.texts if "Client Finder digest" in text]
        self.assertEqual(len(digests), 1)
        run_pipeline(config, PROFILE, self.store, notifier, FakeLLM(), {"wwr": fetcher},
                     now=NOW + timedelta(days=1))
        digests = [text for text in notifier.texts if "Client Finder digest" in text]
        self.assertEqual(len(digests), 2)


if __name__ == "__main__":
    unittest.main()
