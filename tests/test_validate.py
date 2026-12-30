import unittest
from pathlib import Path

from finder.config import load_config
from finder.models import DraftResult, Job, Profile
from finder.profile import load_profile
from finder.settings import ValidationConfig
from finder.util import fingerprint, word_count
from finder.validate import validate_draft

ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
CONFIG = load_config(ROOT / "config.yaml", env={})

JOB_TEXT = ("We need a Python engineer to build APIs and automation for a remote "
            "data platform. We have 150 clients and a small, senior team.")


def make_job(desc: str = JOB_TEXT, company: str = "Acme") -> Job:
    fp = fingerprint("Python backend engineer", company, "https://jobs.test/1")
    return Job(id=fp[:16], source="test", title="Python backend engineer", desc=desc,
               url="https://jobs.test/1", fingerprint=fp, company=company)


PROPOSAL = (
    "Your posting asks for a Python engineer to build APIs and automate integrations, and that is the work I do. "
    "In one engagement I cut a client's manual reporting time from 6 hours to 40 minutes by replacing spreadsheet "
    "handoffs with a tested Python pipeline. I also built a Python/PostgreSQL ingestion API handling 2M records per "
    "day, which matches your need for reliable data movement. My background includes Django, Docker, REST, and AWS, "
    "so I can work inside your existing stack without a long ramp-up. I focus on clear interfaces, small releases, "
    "and measurements you can verify. Clear written updates are part of how I work. I would start by mapping the "
    "current data flow and the highest-friction handoff."
)
QUESTION = "Which integration is causing the most pain right now?"


def draft(proposal: str = PROPOSAL, question: str = QUESTION,
          facts: list[str] | None = None) -> DraftResult:
    return DraftResult(proposal=proposal, question=question,
                       used_fact_ids=["F1", "F2"] if facts is None else facts)


def cfg(**overrides: object) -> ValidationConfig:
    base = dict(on_second_fail="needs_edit", word_min=120, word_max=170,
                banned_phrases=("as an ai", "dear sir"))
    base.update(overrides)
    return ValidationConfig(**base)  # type: ignore[arg-type]


class ValidatorTests(unittest.TestCase):
    def test_valid_draft_passes(self) -> None:
        result = validate_draft(draft(), make_job(), PROFILE, cfg())
        self.assertTrue(result.passed, result.violations)
        self.assertGreaterEqual(word_count(PROPOSAL + " " + QUESTION), 120)

    def test_unknown_fact_id(self) -> None:
        result = validate_draft(draft(facts=["F1", "F99"]), make_job(), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertIn("unknown fact id: F99", result.violations)

    def test_more_than_two_facts(self) -> None:
        result = validate_draft(draft(facts=["F1", "F2", "F3"]), make_job(), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertTrue(any("more than 2 facts" in item for item in result.violations))

    def test_hallucinated_number(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL + " I saved 99% of the budget."),
                                make_job(), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertIn("unsupported number: 99%", result.violations)

    def test_number_token_match_is_not_substring(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL + " I handled 15 clients."),
                                make_job("We have 150 clients."), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertIn("unsupported number: 15", result.violations)
        job_number = validate_draft(draft(proposal=PROPOSAL + " I handled 150 clients."),
                                    make_job("We have 150 clients."), PROFILE, cfg())
        self.assertNotIn("unsupported number: 150", job_number.violations)

    def test_hallucinated_skill(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL.replace("Docker", "Kubernetes")),
                                make_job(), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertIn("unsupported tech: Kubernetes", result.violations)

    def test_skill_from_job_text_is_allowed(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL + " I can use Snowflake here."),
                                make_job(JOB_TEXT + " Experience with Snowflake is welcome."),
                                PROFILE, cfg())
        self.assertNotIn("unsupported tech: Snowflake", result.violations)

    def test_hallucinated_employer(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL + " I worked at Google."),
                                make_job(), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertIn("unsupported employer: Google", result.violations)

    def test_employer_from_ledger_is_allowed(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL + " I worked at Acme Corp."),
                                make_job(), PROFILE, cfg())
        self.assertNotIn("unsupported employer: Acme Corp", result.violations)

    def test_banned_phrase(self) -> None:
        result = validate_draft(draft(proposal=PROPOSAL + " As an AI, I am ready."),
                                make_job(), PROFILE, cfg())
        self.assertFalse(result.passed)
        self.assertIn("banned phrase: as an ai", result.violations)

    def test_non_ledger_url_rejected_and_ledger_url_allowed(self) -> None:
        bad = validate_draft(draft(proposal=PROPOSAL + " See https://evil.test/portfolio."),
                             make_job(), PROFILE, cfg())
        self.assertFalse(bad.passed)
        self.assertIn("unsupported URL: https://evil.test/portfolio", bad.violations)
        good = validate_draft(draft(proposal=PROPOSAL + " See https://github.com/sam-example."),
                              make_job(), PROFILE, cfg())
        self.assertNotIn("unsupported URL: https://github.com/sam-example", good.violations)

    def test_word_count_and_question(self) -> None:
        short = validate_draft(draft(proposal="Too short.", question=""), make_job(), PROFILE, cfg())
        self.assertFalse(short.passed)
        self.assertTrue(any("word count" in item for item in short.violations))
        self.assertIn("missing question", short.violations)
        self.assertIn("proposal must end with a question", short.violations)


if __name__ == "__main__":
    unittest.main()
