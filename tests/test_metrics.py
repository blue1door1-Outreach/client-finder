import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from finder.metrics import (
    RunRecord, action_minutes, approval_rate, funnel, mtd_actions,
    pending_age_hours, record_validation, runs_path, tokens_today,
    validator_rate, write_run,
)
from finder.state import StateStore

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.json"
        self.store = StateStore(self.path, NOW)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_funnel_reads_daily_counters(self) -> None:
        for key in ("fetched", "deduped", "prefiltered", "scored", "threshold"):
            self.store.bump(key, 2, NOW)
        self.assertEqual(funnel(self.store, NOW)["fetched"], 2)
        self.assertEqual(funnel(self.store, NOW)["threshold"], 2)
        self.assertEqual(funnel(self.store, NOW)["approved"], 0)

    def test_mtd_actions_ignores_other_months(self) -> None:
        self.store.daily(NOW)["actions_minutes"] = 5
        self.store.data["metrics"]["daily"]["2026-11-30"] = {"actions_minutes": 99}
        self.assertEqual(mtd_actions(self.store, NOW), 5)

    def test_tokens_and_pending_age(self) -> None:
        self.store.bump("tokens", 1234, NOW)
        self.store.put_pending({"id": "j1", "fingerprint": "f1"},
                               {"proposal": "p"}, {"score": 7},
                               now=NOW - timedelta(hours=5))
        self.store.put_pending({"id": "j2", "fingerprint": "f2"},
                               {"proposal": "p"}, {"score": 7},
                               now=NOW - timedelta(hours=2))
        self.assertEqual(tokens_today(self.store, NOW), 1234)
        self.assertAlmostEqual(pending_age_hours(self.store, NOW) or 0, 5.0)
        self.assertIsNone(pending_age_hours(StateStore(
            Path(self.temp.name) / "empty.json", NOW), NOW))

    def test_validator_rate_needs_a_sample(self) -> None:
        self.assertIsNone(validator_rate(self.store))
        for passed in (True, False, True, True, False):
            record_validation(self.store, passed, NOW)
        self.assertAlmostEqual(validator_rate(self.store) or 0, 0.4)
        self.assertEqual(self.store.daily(NOW)["validator_attempts"], 5)
        self.assertEqual(self.store.daily(NOW)["validator_fail"], 2)

    def test_approval_rate_requires_full_window(self) -> None:
        decisions = self.store.data["metrics"]["recent_decisions"]
        decisions.extend({"status": "rejected", "ts": "x"} for _ in range(29))
        self.assertIsNone(approval_rate(self.store))
        decisions.append({"status": "approved", "ts": "x"})
        self.assertAlmostEqual(approval_rate(self.store) or 0, 1 / 30)
        decisions.extend({"status": "expired", "ts": "x"} for _ in range(10))
        self.assertAlmostEqual(approval_rate(self.store) or 0, 1 / 30)

    def test_record_validation_trims_history(self) -> None:
        for index in range(105):
            record_validation(self.store, index % 2 == 0, NOW)
        recent = self.store.data["metrics"]["recent_validations"]
        self.assertEqual(len(recent), 100)

    def test_write_run_appends_json_lines(self) -> None:
        record = RunRecord(
            started="2026-12-03T12:00:00Z", finished="2026-12-03T12:00:05Z",
            mode="DRY_RUN", seconds=5.0, counters=funnel(self.store, NOW),
            tokens=10, cards=2, queue=0, pending=1, errors=[],
        )
        path = runs_path(self.path)
        write_run(path, record)
        write_run(path, record)
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["cards"], 2)
        self.assertEqual(json.loads(lines[1])["mode"], "DRY_RUN")

    def test_action_minutes_rounds_up(self) -> None:
        self.assertEqual(action_minutes(0), 1)
        self.assertEqual(action_minutes(1), 1)
        self.assertEqual(action_minutes(61), 2)


if __name__ == "__main__":
    unittest.main()
