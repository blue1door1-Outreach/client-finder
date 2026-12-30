import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from finder.authoring import author_job
from finder.config import load_config
from finder.llm_types import LLMResult
from finder.models import Job, Profile
from finder.profile import load_profile
from finder.util import fingerprint

ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_profile(ROOT / "tests" / "fixtures" / "profile.yaml")
CONFIG = load_config(ROOT / "config.yaml", env={})

JOB_DESC = "We need a Python engineer to build APIs and automation. We have 150 clients."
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


def job() -> Job:
    fp = fingerprint("Python engineer", "Acme", "https://jobs.test/1")
    return Job(id=fp[:16], source="test", title="Python engineer", desc=JOB_DESC,
               url="https://jobs.test/1", fingerprint=fp, company="Acme")


def score(score_value: int = 8) -> LLMResult:
    return LLMResult(True, data={"score": score_value, "red_flags": [], "matched_fact_ids": ["F1", "F2"]})


def good() -> LLMResult:
    return LLMResult(True, data={"proposal": PROPOSAL, "used_fact_ids": ["F1", "F2"], "question": QUESTION})


def bad() -> LLMResult:
    return LLMResult(True, data={"proposal": "Too short.", "used_fact_ids": ["F1"], "question": "Why?"})


class SequenceLLM:
    def __init__(self, replies: list[LLMResult]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[Any, ...]] = []

    def complete_json(self, *args: Any, **kwargs: Any) -> LLMResult:
        self.calls.append(args)
        return self.replies.pop(0)


class AuthoringTests(unittest.TestCase):
    def test_successful_first_draft(self) -> None:
        llm = SequenceLLM([score(), good()])
        outcome = author_job(llm, PROFILE, job(), CONFIG)
        self.assertTrue(outcome.validated)
        self.assertEqual(outcome.stage, "validated")
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(outcome.score.score, 8)

    def test_regenerates_once_with_violations(self) -> None:
        llm = SequenceLLM([score(), bad(), good()])
        outcome = author_job(llm, PROFILE, job(), CONFIG)
        self.assertTrue(outcome.validated)
        self.assertEqual(outcome.stage, "validated_after_repair")
        self.assertEqual(len(llm.calls), 3)
        self.assertIn("FIX THESE VALIDATION VIOLATIONS", llm.calls[2][1])
        self.assertIn("word count", llm.calls[2][1])

    def test_second_failure_needs_edit(self) -> None:
        llm = SequenceLLM([score(), bad(), bad()])
        outcome = author_job(llm, PROFILE, job(), CONFIG)
        self.assertFalse(outcome.validated)
        self.assertTrue(outcome.needs_edit)
        self.assertEqual(outcome.stage, "needs_edit")
        self.assertTrue(outcome.draft.needs_edit)
        self.assertTrue(any("word count" in item for item in outcome.draft.violations))

    def test_second_failure_can_drop(self) -> None:
        config = replace(CONFIG, validation=replace(CONFIG.validation, on_second_fail="drop"))
        llm = SequenceLLM([score(), bad(), bad()])
        outcome = author_job(llm, PROFILE, job(), config)
        self.assertTrue(outcome.dropped)
        self.assertEqual(outcome.stage, "validation_dropped")
        self.assertFalse(outcome.validated)

    def test_below_threshold_stops_before_draft(self) -> None:
        llm = SequenceLLM([score(3)])
        outcome = author_job(llm, PROFILE, job(), CONFIG)
        self.assertEqual(outcome.stage, "below_threshold")
        self.assertIsNone(outcome.draft)
        self.assertEqual(len(llm.calls), 1)

    def test_daily_budget_80_percent_pauses_drafting(self) -> None:
        llm = SequenceLLM([score(9)])
        daily_used = int(CONFIG.llm.daily_token_limit * CONFIG.llm.daily_budget_stop_fraction)
        outcome = author_job(llm, PROFILE, job(), CONFIG, daily_used=daily_used)
        self.assertEqual(outcome.stage, "budget_paused")
        self.assertTrue(outcome.exhausted)
        self.assertEqual(len(llm.calls), 1)

    def test_score_exhaustion_propagates(self) -> None:
        llm = SequenceLLM([LLMResult(False, error="TPD", exhausted=True, notices=["llm_429"])])
        outcome = author_job(llm, PROFILE, job(), CONFIG)
        self.assertTrue(outcome.exhausted)
        self.assertEqual(outcome.stage, "score_failed")
        self.assertIn("llm_429", outcome.notices)

    def test_draft_failure_without_facts(self) -> None:
        empty = Profile(identity=PROFILE.identity, rules=PROFILE.rules, facts=[])
        llm = SequenceLLM([score()])
        outcome = author_job(llm, empty, job(), CONFIG)
        self.assertEqual(outcome.stage, "draft_failed")
        self.assertIn("refusing to invent", outcome.error or "")
        self.assertEqual(len(llm.calls), 1)


if __name__ == "__main__":
    unittest.main()
