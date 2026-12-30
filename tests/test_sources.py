import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import requests

from finder.settings import SourceConfig
from finder.sources import base, reddit, remoteok, remotive, wwr

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def source(name: str = "test", minutes: int = 60) -> SourceConfig:
    return SourceConfig(name=name, enabled=True, url="https://example.test/feed",
                        min_interval_minutes=minutes, timeout_seconds=15,
                        backoff_minutes=60, label=name)


class FakeResponse:
    def __init__(self, status: int = 200, content: bytes = b"{}") -> None:
        self.status_code = status
        self.content = content

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


class SourceParseTests(unittest.TestCase):
    def test_wwr_feed(self) -> None:
        jobs = wwr.parse_feed((FIXTURES / "wwr.xml").read_bytes(), NOW, "wwr", 6000)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].company, "Acme")
        self.assertEqual(jobs[0].title, "Python Backend Engineer")
        self.assertEqual(jobs[0].contact_email, "jobs@acme.test")
        self.assertEqual(jobs[0].posted_at, "2026-12-03T10:00:00Z")
        self.assertIsNone(jobs[1].posted_at)
        self.assertNotIn("<b>", jobs[0].desc)

    def test_remoteok_skips_element_zero(self) -> None:
        jobs = remoteok.parse_json((FIXTURES / "remoteok.json").read_bytes(), NOW, "remoteok", 6000)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].company, "Beta Labs")
        self.assertTrue(jobs[0].url.startswith("https://remoteok.com/"))
        self.assertEqual(jobs[1].posted_at, "2026-12-03T11:00:10Z")

    def test_remotive_feed(self) -> None:
        jobs = remotive.parse_remotive((FIXTURES / "remotive.json").read_bytes(), NOW, "remotive", 6000)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].company, "Delta Works")
        self.assertEqual(jobs[0].posted_at, "2026-12-02T09:30:00Z")

    def test_reddit_feed(self) -> None:
        jobs = reddit.parse_reddit((FIXTURES / "reddit.xml").read_bytes(), NOW, "reddit", 6000)
        self.assertEqual(len(jobs), 1)
        self.assertIn("Python", jobs[0].title)
        self.assertEqual(jobs[0].source, "reddit")

    def test_huge_description_is_capped(self) -> None:
        job = base.make_job("x", "Title", "word " * 5000, "https://x.test/1", None, None, 500)
        self.assertLessEqual(len(job.desc), 501)

    def test_odd_encoding_is_decoded(self) -> None:
        self.assertIn("café", base.decode(b"caf\xe9"))

    def test_future_and_missing_dates_tolerated(self) -> None:
        jobs = remoteok.parse_json(b'[{"id":"0","legal":"x"},{"id":"1","position":"A","url":"https://x.test/1"}]',
                                   NOW, "remoteok", 1000)
        self.assertEqual(len(jobs), 1)
        self.assertIsNone(jobs[0].posted_at)


class SourceFailureTests(unittest.TestCase):
    def test_timeout_never_raises(self) -> None:
        cfg = source()
        with patch("finder.sources.base.requests.get", side_effect=requests.Timeout("boom")):
            result = wwr.fetch(cfg, NOW, None, "ua")
        self.assertEqual(result.jobs, [])
        self.assertIn("Timeout", result.error or "")

    def test_403_and_429(self) -> None:
        cfg = source()
        for status in (403, 429):
            with patch("finder.sources.base.requests.get", return_value=FakeResponse(status, b"")):
                result = remoteok.fetch(cfg, NOW, None, "ua")
            self.assertIn(f"HTTP {status}", result.error or "")

    def test_html_instead_of_feed(self) -> None:
        cfg = source()
        with patch("finder.sources.base.requests.get",
                   return_value=FakeResponse(200, b"<!DOCTYPE html><html>blocked</html>")):
            result = wwr.fetch(cfg, NOW, None, "ua")
        self.assertIn("HTML", result.error or "")

    def test_invalid_json(self) -> None:
        cfg = source()
        with patch("finder.sources.base.requests.get", return_value=FakeResponse(200, b"not json")):
            result = remotive.fetch(cfg, NOW, None, "ua")
        self.assertIn("JSON", result.error or "")

    def test_min_interval_skips_without_network(self) -> None:
        cfg = source()
        with patch("finder.sources.base.requests.get") as get:
            result = wwr.fetch(cfg, NOW, NOW - timedelta(minutes=5), "ua")
        self.assertTrue(result.skipped)
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
