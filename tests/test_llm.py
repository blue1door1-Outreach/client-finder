import json
import unittest
from typing import Any

from finder.llm import LLMClient
from finder.settings import LLMConfig

KEY = "gsk_abcdefghijklmnopqrstuvwxyz123456"
SCHEMA = {"type": "object", "properties": {"score": {"type": "integer"}}, "required": ["score"]}


def cfg(**overrides: Any) -> LLMConfig:
    base = dict(
        base_url="https://api.groq.test/openai/v1",
        model_chain=("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
        reasoning_effort="low",
        max_tokens_score=300,
        max_tokens_draft=700,
        max_output_chars=12000,
        per_run_token_ceiling=12000,
        daily_token_limit=200000,
        daily_budget_stop_fraction=0.8,
        request_timeout_seconds=20,
        max_retry_wait_seconds=8,
        check_models_on_startup=True,
    )
    base.update(overrides)
    return LLMConfig(**base)  # type: ignore[arg-type]


class FakeResponse:
    def __init__(self, status: int, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        self.status_code = status
        self.payload = payload
        self.headers = headers or {}
        self.text = json.dumps(payload)

    def json(self) -> dict[str, Any]:
        return self.payload


class FakeSession:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, headers: dict[str, str], json: dict[str, Any], timeout: int) -> Any:
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def success(content: str, tokens: int = 123, headers: dict[str, str] | None = None) -> FakeResponse:
    return FakeResponse(200, {
        "choices": [{"message": {"content": content}}],
        "usage": {"total_tokens": tokens},
    }, headers)


def run(client: LLMClient) -> Any:
    return client.complete_json("system", "user", SCHEMA, "job_score", 300, 0.2)


class LLMClientTests(unittest.TestCase):
    def test_success_payload_and_headers(self) -> None:
        session = FakeSession([success('{"score": 7}', headers={"x-ratelimit-remaining-tokens": "500"})])
        client = LLMClient(cfg(), KEY, session=session)
        reply = run(client)
        self.assertTrue(reply.ok)
        self.assertEqual(reply.data, {"score": 7})
        self.assertEqual(reply.model, "openai/gpt-oss-120b")
        self.assertEqual(reply.tokens_used, 123)
        self.assertEqual(client.remaining_tokens, 500)
        payload = session.calls[0]["json"]
        self.assertEqual(payload["reasoning_effort"], "low")
        self.assertEqual(payload["max_completion_tokens"], 300)
        self.assertEqual(payload["response_format"]["json_schema"]["strict"], True)
        self.assertEqual(payload["response_format"]["json_schema"]["schema"], SCHEMA)

    def test_tokens_used_is_per_call_delta(self) -> None:
        session = FakeSession([
            success('{"score": 1}', tokens=100),
            success('{"score": 2}', tokens=50),
        ])
        client = LLMClient(cfg(model_chain=("openai/gpt-oss-120b",)), KEY, session=session)
        first = run(client)
        second = run(client)
        self.assertEqual(first.tokens_used, 100)
        self.assertEqual(second.tokens_used, 50)
        self.assertEqual(client.tokens_used, 150)

    def test_invalid_json_repaired_once(self) -> None:
        session = FakeSession([success("not json"), success('{"score": 8}')])
        client = LLMClient(cfg(), KEY, session=session)
        reply = run(client)
        self.assertTrue(reply.ok)
        self.assertEqual(reply.data, {"score": 8})
        self.assertEqual(len(session.calls), 2)
        self.assertIn("Previous output", session.calls[1]["json"]["messages"][1]["content"])

    def test_invalid_json_twice_is_discarded(self) -> None:
        session = FakeSession([success("nope"), success("still nope")])
        client = LLMClient(cfg(), KEY, session=session)
        reply = run(client)
        self.assertFalse(reply.ok)
        self.assertIn("invalid JSON after repair", reply.error or "")
        self.assertEqual(len(session.calls), 2)

    def test_404_falls_back_to_next_model(self) -> None:
        session = FakeSession([
            FakeResponse(404, {"error": {"message": "model not found"}}),
            success('{"score": 6}'),
        ])
        client = LLMClient(cfg(), KEY, session=session)
        reply = run(client)
        self.assertTrue(reply.ok)
        self.assertEqual(reply.model, "openai/gpt-oss-20b")
        self.assertIn("model_missing:openai/gpt-oss-120b", reply.notices)
        self.assertEqual(session.calls[1]["json"]["model"], "openai/gpt-oss-20b")

    def test_429_honors_retry_after(self) -> None:
        session = FakeSession([
            FakeResponse(429, {"error": {"message": "rate limit"}}, {"retry-after": "1.5", "x-ratelimit-remaining-requests": "4"}),
            success('{"score": 6}'),
        ])
        sleeps: list[float] = []
        client = LLMClient(cfg(), KEY, session=session, sleep=sleeps.append)
        reply = run(client)
        self.assertTrue(reply.ok)
        self.assertEqual(sleeps, [1.5])
        self.assertEqual(len(session.calls), 2)

    def test_429_daily_exhaustion_stops_immediately(self) -> None:
        session = FakeSession([
            FakeResponse(429, {"error": {"message": "tokens per day exceeded"}},
                         {"x-ratelimit-remaining-requests": "0"}),
            success('{"score": 6}'),
        ])
        client = LLMClient(cfg(), KEY, session=session)
        reply = run(client)
        self.assertFalse(reply.ok)
        self.assertTrue(reply.exhausted)
        self.assertEqual(len(session.calls), 1)

    def test_budgets_prevent_http_calls(self) -> None:
        session = FakeSession([])
        reply = run(LLMClient(cfg(daily_token_limit=100), KEY, daily_used=100, session=session))
        self.assertTrue(reply.exhausted)
        self.assertEqual(reply.notices, ["llm_budget_exhausted"])
        self.assertEqual(session.calls, [])
        reply = run(LLMClient(cfg(per_run_token_ceiling=10), KEY, session=session))
        self.assertTrue(reply.exhausted)

    def test_missing_key_is_exhausted_without_http(self) -> None:
        session = FakeSession([])
        reply = run(LLMClient(cfg(), "", session=session))
        self.assertTrue(reply.exhausted)
        self.assertEqual(reply.notices, ["missing_groq_key"])
        self.assertEqual(session.calls, [])

    def test_redacts_api_key(self) -> None:
        session = FakeSession([FakeResponse(401, {"error": {"message": f"bad key {KEY}"}})])
        reply = run(LLMClient(cfg(model_chain=("openai/gpt-oss-120b",)), KEY, session=session))
        self.assertFalse(reply.ok)
        self.assertNotIn(KEY, reply.error or "")
        self.assertIn("REDACTED", reply.error or "")

    def test_structured_output_400_falls_back_to_json_mode(self) -> None:
        session = FakeSession([
            FakeResponse(400, {"error": {"message": "response_format json_schema not supported"}}),
            success('{"score": 5}'),
        ])
        reply = run(LLMClient(cfg(), KEY, session=session))
        self.assertTrue(reply.ok)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(session.calls[1]["json"]["response_format"], {"type": "json_object"})

    def test_all_models_404_sets_exhausted(self) -> None:
        session = FakeSession([
            FakeResponse(404, {"error": {"message": "no"}}),
            FakeResponse(404, {"error": {"message": "no"}}),
        ])
        reply = run(LLMClient(cfg(), KEY, session=session))
        self.assertFalse(reply.ok)
        self.assertTrue(reply.exhausted)
        self.assertEqual(len(reply.notices), 2)


if __name__ == "__main__":
    unittest.main()
