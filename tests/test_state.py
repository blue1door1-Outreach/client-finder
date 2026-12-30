import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from finder.state import StateStore
from finder.state_data import backup_path, migrate_state


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.json"
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_missing_state_defaults_and_roundtrip(self) -> None:
        store = StateStore(self.path, self.now)
        self.assertEqual(store.data["schema_version"], 1)
        store.mark_seen("abc", self.now)
        store.put_pending(
            {"id": "job1", "fingerprint": "abc", "contact_email": None},
            {"proposal": "p", "used_fact_ids": [], "question": "q"},
            {"score": 7, "red_flags": [], "matched_fact_ids": []},
            now=self.now,
        )
        store.save(self.now)
        store.save(self.now)
        self.assertFalse(self.path.with_name("state.json.tmp").exists())
        self.assertTrue(backup_path(self.path).exists())
        reloaded = StateStore(self.path, self.now)
        self.assertEqual(reloaded.data["seen"]["abc"], "2026-12-03T12:00:00Z")
        self.assertEqual(reloaded.pending["job1"]["status"], "sending")
        self.assertFalse(reloaded.restored_from_backup)
        self.assertTrue(backup_path(self.path).exists())

    def test_migrates_v0_state(self) -> None:
        self.path.write_text(json.dumps({"seen": {"old": "2026-01-01T00:00:00Z"}, "pending": {}}), encoding="utf-8")
        store = StateStore(self.path, self.now)
        self.assertEqual(store.data["schema_version"], 1)
        for key in ("tg_offset", "source_health", "metrics", "llm_queue", "handled", "paused",
                    "approval_outbox"):
            self.assertIn(key, store.data)
        migrate_state(store.data)
        self.assertIn("daily", store.data["metrics"])
        self.assertIn("recent_validations", store.data["metrics"])

    def test_corrupt_state_restores_backup_and_moves_bad_file(self) -> None:
        backup_path(self.path).write_text(json.dumps({"schema_version": 1, "seen": {"kept": "2026-12-01T00:00:00Z"}}), encoding="utf-8")
        self.path.write_text("{not valid json", encoding="utf-8")
        store = StateStore(self.path, self.now)
        self.assertTrue(store.restored_from_backup)
        self.assertIn("kept", store.seen)
        self.assertIn("backup restored", str(store.load_error))
        self.assertFalse(self.path.exists())
        self.assertTrue(list(self.path.parent.glob("state.json.corrupt-*")))

    def test_corrupt_state_without_backup_uses_defaults(self) -> None:
        self.path.write_text("[]", encoding="utf-8")
        store = StateStore(self.path, self.now)
        self.assertTrue(store.restored_from_backup)
        self.assertIn("defaults used", str(store.load_error))
        self.assertEqual(store.seen, {})

    def test_prunes_seen_and_handled(self) -> None:
        store = StateStore(self.path, self.now)
        store.seen["old"] = (self.now - timedelta(days=60)).isoformat()
        store.seen["new"] = self.now.isoformat()
        store.handled["oldjob"] = (self.now - timedelta(days=10)).isoformat()
        store.handled["newjob"] = self.now.isoformat()
        store.prune(self.now, seen_days=45)
        self.assertNotIn("old", store.seen)
        self.assertIn("new", store.seen)
        self.assertNotIn("oldjob", store.handled)
        self.assertIn("newjob", store.handled)

    def test_double_save_keeps_previous_snapshot(self) -> None:
        store = StateStore(self.path, self.now)
        store.mark_seen("one", self.now)
        store.save(self.now)
        store.mark_seen("two", self.now)
        store.save(self.now)
        backup = json.loads(backup_path(self.path).read_text(encoding="utf-8"))
        self.assertIn("one", backup["seen"])
        self.assertNotIn("two", backup["seen"])


if __name__ == "__main__":
    unittest.main()
