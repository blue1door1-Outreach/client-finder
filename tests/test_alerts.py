import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from finder.alerts import alert_once, evaluate
from finder.config import load_config
from finder.metrics import record_validation
from finder.notify import SendResult
from finder.state import StateStore

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "config.yaml", env={})
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


class FakeNotifier:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.texts: list[str] = []

    def send_text(self, text: str) -> SendResult:
        self.texts.append(text)
        return SendResult(self.ok, error=None if self.ok else "telegram down")


class AlertTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = StateStore(Path(self.temp.name) / "state.json", NOW)
        self.notifier = FakeNotifier()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_once_per_cooldown(self) -> None:
        self.assertTrue(alert_once(self.store, self.notifier, "k", "first", NOW))
        self.assertFalse(alert_once(self.store, self.notifier, "k", "second", NOW))
        self.assertEqual(self.notifier.texts, ["first"])
        later = NOW + timedelta(hours=25)
        self.assertTrue(alert_once(self.store, self.notifier, "k", "third", later))
        self.assertEqual(self.notifier.texts, ["first", "third"])

    def test_failed_send_is_retried(self) -> None:
        self.notifier.ok = False
        self.assertFalse(alert_once(self.store, self.notifier, "k", "first", NOW))
        self.assertNotIn("k", self.store.data["metrics"]["alerts"])
        self.notifier.ok = True
        self.assertTrue(alert_once(self.store, self.notifier, "k", "first", NOW))

    def test_source_failure_and_empty_alerts(self) -> None:
        self.store.source_health["wwr"] = {"fail_streak": 3, "success_streak": 0,
                                           "empty_streak": 0, "last_error": "HTTP 403"}
        keys = evaluate(self.store, CONFIG, self.notifier, NOW)
        self.assertIn("source_fail:wwr", keys)
        self.assertIn("HTTP 403", self.notifier.texts[-1])

        self.store.source_health["remotive"] = {"fail_streak": 0, "success_streak": 3,
                                                "empty_streak": 3}
        keys = evaluate(self.store, CONFIG, self.notifier, NOW)
        self.assertIn("source_empty:remotive", keys)
        self.assertIn("no jobs", self.notifier.texts[-1])

    def test_budget_and_actions_alerts(self) -> None:
        self.store.bump("tokens", 160000, NOW)
        self.store.bump("actions_minutes", 1600, NOW)
        keys = evaluate(self.store, CONFIG, self.notifier, NOW)
        self.assertIn("tpd_80", keys)
        self.assertIn("actions_80", keys)

    def test_validator_and_approval_rate_alerts(self) -> None:
        for passed in (True, False, True, True, False):
            record_validation(self.store, passed, NOW)
        self.store.data["metrics"]["recent_decisions"].extend(
            {"status": "rejected", "ts": "x"} for _ in range(30)
        )
        keys = evaluate(self.store, CONFIG, self.notifier, NOW)
        self.assertIn("validator_fail", keys)
        self.assertIn("approval_low", keys)

    def test_digest_stale_alert(self) -> None:
        self.store.data["last_digest"] = (NOW - timedelta(hours=49)).isoformat()
        keys = evaluate(self.store, CONFIG, self.notifier, NOW)
        self.assertIn("digest_stale", keys)

    def test_llm_model_and_state_alerts(self) -> None:
        keys = evaluate(self.store, CONFIG, self.notifier, NOW,
                        llm_exhausted=True, notices=["model_missing:openai/gpt-oss-120b"],
                        state_error="backup restored")
        self.assertIn("llm_unavailable", keys)
        self.assertIn("model_missing:openai/gpt-oss-120b", keys)
        self.assertIn("state_recovered", keys)
        self.assertIn("backup restored", " ".join(self.notifier.texts))

    def test_no_alerts_when_conditions_are_absent(self) -> None:
        self.assertEqual(evaluate(self.store, CONFIG, self.notifier, NOW), [])
        self.assertEqual(self.notifier.texts, [])


if __name__ == "__main__":
    unittest.main()
