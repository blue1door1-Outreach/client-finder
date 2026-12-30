import unittest
from pathlib import Path

from finder.config import ConfigError
from finder.profile import load_profile

ROOT = Path(__file__).resolve().parents[1]


class ProfileTests(unittest.TestCase):
    def test_shipped_profile_parses(self) -> None:
        profile = load_profile(ROOT / "profile.yaml")
        self.assertEqual(profile.name, "Mehedi Hasan Mahfuz")
        self.assertEqual(profile.email, "mehedi1hasan1mahfuz1@gmail.com")
        self.assertEqual([fact.id for fact in profile.facts],
                         ["F1", "F2", "F3", "F4", "F5", "F6", "F7"])
        self.assertEqual(profile.fact_map["F1"].type, "employer")
        self.assertEqual(profile.fact_map["F1"].numbers, ["2025"])
        self.assertIn("WordPress", profile.skills)
        self.assertIn("https://mehedi-hasan-frontend.netlify.app/base", profile.links)
        self.assertIn("en", profile.languages)

    def test_profile_fixture_parses_facts(self) -> None:
        profile = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
        self.assertEqual([fact.id for fact in profile.facts], ["F1", "F2", "F3"])
        self.assertEqual(profile.fact_map["F1"].numbers, ["6 hours", "40 minutes"])

    def test_duplicate_fact_ids_rejected(self) -> None:
        path = ROOT / "tests" / "_dupe_profile.yaml"
        path.write_text(
            "identity:\n  name: A\n  email: a@example.com\n"
            "facts:\n  - id: F1\n    type: skill\n    text: Python\n"
            "  - id: F1\n    type: result\n    text: Did a thing\n",
            encoding="utf-8",
        )
        try:
            with self.assertRaises(ConfigError):
                load_profile(path)
        finally:
            path.unlink(missing_ok=True)

    def test_bad_fact_type_rejected(self) -> None:
        path = ROOT / "tests" / "_bad_profile.yaml"
        path.write_text(
            "identity:\n  name: A\n  email: a@example.com\n"
            "facts:\n  - id: F1\n    type: magic\n    text: Waves wand\n",
            encoding="utf-8",
        )
        try:
            with self.assertRaises(ConfigError):
                load_profile(path)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
