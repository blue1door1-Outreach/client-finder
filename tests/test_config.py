import unittest
from pathlib import Path

from finder.config import ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.yaml"


class ConfigTests(unittest.TestCase):
    def test_default_mode_is_dry_run(self) -> None:
        config = load_config(CONFIG, env={})
        self.assertEqual(config.mode, "DRY_RUN")
        self.assertEqual(config.llm.base_url, "https://tokenharbor.ai/v1")
        self.assertEqual(config.llm.api_key_env, "TOKEN_HARBOR_API_KEY")
        self.assertEqual(config.llm.model_chain, ("deepseek-v4.1-flash:free", "mimo-v2.6-flash:free"))
        self.assertEqual(config.llm.reasoning_effort, "low")
        self.assertEqual(config.state_path.name, "state.json")

    def test_tokenharbor_key_selects_primary_provider(self) -> None:
        config = load_config(CONFIG, env={"TOKEN_HARBOR_API_KEY": "thk_live_test",
                                          "GROQ_API_KEY": "gsk_test"})
        self.assertEqual(config.llm.base_url, "https://tokenharbor.ai/v1")
        self.assertEqual(config.llm.api_key_env, "TOKEN_HARBOR_API_KEY")
        self.assertEqual(config.secrets.llm_api_key, "thk_live_test")
        self.assertIsNone(config.llm.fallback)

    def test_groq_key_is_used_only_as_fallback(self) -> None:
        config = load_config(CONFIG, env={"GROQ_API_KEY": "gsk_test"})
        self.assertEqual(config.llm.base_url, "https://api.groq.com/openai/v1")
        self.assertEqual(config.llm.api_key_env, "GROQ_API_KEY")
        self.assertEqual(config.llm.model_chain, ("openai/gpt-oss-120b", "openai/gpt-oss-20b"))
        self.assertEqual(config.secrets.llm_api_key, "gsk_test")
        self.assertIsNone(config.llm.fallback)

    def test_no_llm_key_leaves_primary_provider_unset(self) -> None:
        config = load_config(CONFIG, env={})
        self.assertEqual(config.llm.api_key_env, "TOKEN_HARBOR_API_KEY")
        self.assertEqual(config.secrets.llm_api_key, "")

    def test_mode_override_wins(self) -> None:
        config = load_config(CONFIG, env={"FINDER_MODE": "SEED"}, mode_override="DRY_RUN")
        self.assertEqual(config.mode, "DRY_RUN")

    def test_live_lists_missing_secret_names_only(self) -> None:
        with self.assertRaises(ConfigError) as caught:
            load_config(CONFIG, env={"FINDER_MODE": "LIVE"})
        message = str(caught.exception)
        self.assertIn("TELEGRAM_BOT_TOKEN", message)
        self.assertIn("TELEGRAM_CHAT_ID", message)
        self.assertNotIn("super-secret", message)

    def test_live_accepts_secrets(self) -> None:
        config = load_config(CONFIG, env={
            "FINDER_MODE": "LIVE",
            "TELEGRAM_BOT_TOKEN": "123456:abcdefghijklmnopqrstuvwxyz",
            "TELEGRAM_CHAT_ID": "42",
        })
        self.assertEqual(config.mode, "LIVE")
        self.assertEqual(config.secrets.telegram_chat_id, 42)

    def test_rejects_user_agent_without_contact_url(self) -> None:
        text = CONFIG.read_text(encoding="utf-8").replace(
            'user_agent: "ClientFinder/1.0 (+https://github.com/your-handle/client-finder; personal job search)"',
            'user_agent: "ClientFinder/1.0"',
        )
        path = ROOT / "tests" / "_bad_config.yaml"
        path.write_text(text, encoding="utf-8")
        try:
            with self.assertRaises(ConfigError):
                load_config(path, env={})
        finally:
            path.unlink(missing_ok=True)

    def test_source_intervals_and_email_defaults(self) -> None:
        config = load_config(CONFIG, env={})
        self.assertEqual(config.sources["remotive"].min_interval_minutes, 360)
        self.assertGreaterEqual(config.sources["remotive"].min_interval_minutes, 360)
        self.assertFalse(config.email.enabled)
        self.assertEqual(config.validation.on_second_fail, "needs_edit")


if __name__ == "__main__":
    unittest.main()
