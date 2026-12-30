import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from finder.config import load_config
from finder.digest import digest_due, digest_stale, mark_digest, render_digest
from finder.run_types import RunSummary
from finder.state import StateStore

ROOT = Path(__file__).resolve().parents[1]
BASE = load_config(ROOT / "config.yaml", env={})
CONFIG = replace(BASE, timezone="UTC", metrics=replace(BASE.metrics, digest_hour=9))
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


class DigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = StateStore(Path(self.temp.name) / "state.json", NOW)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_due_after_local_digest_hour_once_per_day(self) -> None:
        before = NOW.replace(hour=8, minute=59)
        self.assertFalse(digest_due(CONFIG, self.store, before))
        self.assertTrue(digest_due(CONFIG, self.store, NOW))
        mark_digest(self.store, NOW)
        self.assertFalse(digest_due(CONFIG, self.store, NOW.replace(hour=23)))
        tomorrow = NOW + timedelta(days=1)
        self.assertTrue(digest_due(CONFIG, self.store, tomorrow))

    def test_due_uses_configured_timezone(self) -> None:
        config = replace(CONFIG, timezone="Asia/Tokyo")
        utc_midnight = datetime(2026, 12, 3, 0, 30, tzinfo=timezone.utc)
        self.assertTrue(digest_due(config, self.store, utc_midnight))
        mark_digest(self.store, utc_midnight)
        self.assertFalse(digest_due(config, self.store,
                                    datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)))
        self.assertTrue(digest_due(config, self.store,
                                   datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc)))

    def test_digest_stale_only_after_a_previous_digest(self) -> None:
        self.assertFalse(digest_stale(self.store, NOW))
        self.store.data["last_digest"] = "2026-12-01T11:00:00Z"
        self.assertTrue(digest_stale(self.store, NOW))
        self.store.data["last_digest"] = "2026-12-02T13:00:00Z"
        self.assertFalse(digest_stale(self.store, NOW))

    def test_render_contains_funnel_ops_and_sources(self) -> None:
        for key in ("fetched", "deduped", "prefiltered", "scored", "threshold",
                    "drafted", "validated", "sent", "approved", "rejected"):
            self.store.bump(key, 1, NOW)
        self.store.bump("tokens", 500, NOW)
        self.store.bump("llm_429", 2, NOW)
        self.store.put_pending({"id": "j", "fingerprint": "f"},
                               {"proposal": "p"}, {"score": 7},
                               now=NOW - timedelta(hours=3))
        self.store.data["llm_queue"] = [{"fingerprint": "f"}]
        self.store.source_health["wwr"] = {"success_streak": 4, "fail_streak": 0,
                                           "empty_streak": 0}
        summary = RunSummary("DRY_RUN", fetched=2, cards=1, queued=0, seconds=1.5)
        text = render_digest(CONFIG, self.store, NOW, summary)
        self.assertIn("Client Finder digest", text)
        self.assertIn("fetched 1 -> deduped 1", text)
        self.assertIn("tokens 500/200000", text)
        self.assertIn("429s 2", text)
        self.assertIn("Pending: 1 (oldest 3.0h)", text)
        self.assertIn("Queue: 1", text)
        self.assertIn("wwr ok=4 fail=0 empty=0", text)
        self.assertIn("This run: 1.5s", text)
        self.assertIn("Mode: DRY_RUN", text)

    def test_render_includes_recent_errors(self) -> None:
        summary = RunSummary("LIVE", errors=["source failed", "card send failed"])
        text = render_digest(CONFIG, self.store, NOW, summary)
        self.assertIn("Errors: source failed; card send failed", text)


if __name__ == "__main__":
    unittest.main()
