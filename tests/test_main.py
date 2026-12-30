import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from finder.config import load_config
from finder.main import main
from finder.models import FetchResult, Profile
from finder.profile import load_profile
from finder.settings import Secrets

ROOT = Path(__file__).resolve().parents[1]
BASE = load_config(ROOT / "config.yaml", env={})
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")


def empty_fetcher(source, now, last, ua, cap):
    return FetchResult(jobs=[])


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_help_exits_zero(self) -> None:
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main(["--help"])
        self.assertEqual(caught.exception.code, 0)

    def test_dry_run_without_jobs_returns_zero_and_writes_state(self) -> None:
        config = replace(BASE, state_path=Path(self.temp.name) / "state.json")
        fetchers = {name: empty_fetcher for name in ("wwr", "remoteok", "remotive")}
        output = io.StringIO()
        with patch("finder.main.load_config", return_value=config), \
                patch("finder.main.load_profile", return_value=PROFILE), \
                patch("finder.main.FETCHERS", fetchers):
            with redirect_stdout(output), redirect_stderr(io.StringIO()):
                code = main([])
        self.assertEqual(code, 0)
        self.assertIn("DRY_RUN: fetched=0", output.getvalue())
        self.assertTrue(config.state_path.exists())
        self.assertTrue((Path(self.temp.name) / "runs.jsonl").exists())

    def test_live_refuses_empty_profile(self) -> None:
        config = replace(BASE, mode="LIVE",
                         state_path=Path(self.temp.name) / "state.json",
                         secrets=Secrets(telegram_bot_token="token", telegram_chat_id=1,
                                         groq_api_key="key"))
        empty = Profile(identity=PROFILE.identity, rules=[], facts=[])
        error = io.StringIO()
        with patch("finder.main.load_config", return_value=config), \
                patch("finder.main.load_profile", return_value=empty):
            with redirect_stderr(error):
                code = main([])
        self.assertEqual(code, 2)
        self.assertIn("verified facts", error.getvalue())

    def test_live_refuses_disabled_telegram(self) -> None:
        config = replace(BASE, mode="LIVE",
                         state_path=Path(self.temp.name) / "state.json",
                         telegram=replace(BASE.telegram, enabled=False),
                         secrets=Secrets(telegram_bot_token="token", telegram_chat_id=1,
                                         groq_api_key="key"))
        error = io.StringIO()
        with patch("finder.main.load_config", return_value=config), \
                patch("finder.main.load_profile", return_value=PROFILE):
            with redirect_stderr(error):
                code = main([])
        self.assertEqual(code, 2)
        self.assertIn("telegram.enabled", error.getvalue())


if __name__ == "__main__":
    unittest.main()
