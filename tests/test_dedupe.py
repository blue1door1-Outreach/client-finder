import unittest

from finder.dedupe import dedupe_jobs
from finder.models import Job
from finder.util import fingerprint, normalize_url


def job(title: str, company: str, url: str, source: str = "a") -> Job:
    fp = fingerprint(title, company, url)
    return Job(id=fp[:16], source=source, title=title, desc="x", url=url,
               fingerprint=fp, company=company)


class DedupeTests(unittest.TestCase):
    def test_cross_board_duplicate_uses_title_and_company(self) -> None:
        first = job("Python Backend Engineer", "Acme", "https://wwr.test/acme-python", "wwr")
        second = job("python backend engineer!", "ACME", "https://remoteok.com/123", "remoteok")
        result = dedupe_jobs([first, second], {})
        self.assertEqual(len(result.unique), 1)
        self.assertEqual(len(result.duplicates), 1)
        self.assertEqual(result.unique[0].source, "wwr")

    def test_already_seen_is_dropped(self) -> None:
        item = job("Data Engineer", "Beta", "https://x.test/1")
        result = dedupe_jobs([item], {item.fingerprint: "2026-12-03T00:00:00Z"})
        self.assertEqual(result.unique, [])
        self.assertEqual(len(result.duplicates), 1)

    def test_batch_duplicate_is_dropped(self) -> None:
        first = job("Data Engineer", "Beta", "https://x.test/1")
        second = job("Data Engineer", "Beta", "https://x.test/2")
        result = dedupe_jobs([first, second], {})
        self.assertEqual([item.url for item in result.unique], ["https://x.test/1"])

    def test_url_normalization_ignores_tracking_and_case(self) -> None:
        self.assertEqual(
            normalize_url("https://WWW.Example.com/jobs/1/?utm_source=x&b=2#top"),
            "https://example.com/jobs/1?b=2",
        )

    def test_title_only_falls_back_to_url(self) -> None:
        first = job("", "", "https://x.test/1")
        second = job("", "", "https://x.test/1?utm_source=a")
        self.assertEqual(first.fingerprint, second.fingerprint)


if __name__ == "__main__":
    unittest.main()
