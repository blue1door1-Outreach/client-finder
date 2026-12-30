import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from finder.settings import TelegramConfig
from finder.telegram import (
    TelegramClient, is_authorized_callback, is_authorized_message,
)

TOKEN = "123456:abcdefghijklmnopqrstuvwxyz"
CHAT = 42


class FakeResponse:
    def __init__(self, status: int, payload: dict[str, Any]) -> None:
        self.status_code = status
        self.payload = payload

    def json(self) -> dict[str, Any]:
        return self.payload


class FakeSession:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, json: dict[str, Any], timeout: int) -> Any:
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeStore:
    def __init__(self, offset: int = 0) -> None:
        self.data: dict[str, Any] = {"tg_offset": offset}
        self.saves = 0

    def save(self) -> None:
        self.saves += 1


def client(session: FakeSession, sleep: Any = None,
           cfg: TelegramConfig | None = None) -> TelegramClient:
    return TelegramClient(TOKEN, CHAT, cfg or TelegramConfig(), session=session,
                          sleep=sleep or (lambda _seconds: None))


def message_update(update_id: int, sender: int = CHAT, chat: int = CHAT,
                   text: str = "hello") -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {"from": {"id": sender}, "chat": {"id": chat}, "text": text},
    }


def callback_update(update_id: int, sender: int = CHAT,
                    chat: int = CHAT) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "callback_query": {"id": "cb", "from": {"id": sender},
                           "message": {"chat": {"id": chat}}, "data": "ap:job1"},
    }


class AuthTests(unittest.TestCase):
    def test_message_auth_requires_sender_and_chat_match(self) -> None:
        self.assertTrue(is_authorized_message(message_update(1), CHAT))
        self.assertFalse(is_authorized_message(message_update(1, sender=99), CHAT))
        self.assertFalse(is_authorized_message(message_update(1, chat=-100), CHAT))
        self.assertFalse(is_authorized_message({}, CHAT))
        self.assertFalse(is_authorized_message(message_update(1), 0))

    def test_callback_auth_requires_sender_and_chat_match(self) -> None:
        self.assertTrue(is_authorized_callback(callback_update(1), CHAT))
        self.assertFalse(is_authorized_callback(callback_update(1, sender=99), CHAT))
        self.assertFalse(is_authorized_callback(callback_update(1, chat=-100), CHAT))
        self.assertFalse(is_authorized_callback({"message": {}}, CHAT))
        self.assertFalse(is_authorized_callback(callback_update(1), 0))


class ClientTests(unittest.TestCase):
    def test_send_message_payload(self) -> None:
        session = FakeSession([FakeResponse(200, {"ok": True, "result": {"message_id": 7}})])
        result = client(session).send_message("hi", {"inline_keyboard": []}, "HTML")
        self.assertTrue(result.ok)
        self.assertEqual(result.result, {"message_id": 7})
        payload = session.calls[0]["json"]
        self.assertEqual(payload["chat_id"], CHAT)
        self.assertEqual(payload["text"], "hi")
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertTrue(payload["disable_web_page_preview"])
        self.assertEqual(session.calls[0]["timeout"], 20)
        self.assertTrue(session.calls[0]["url"].endswith("/sendMessage"))

    def test_get_updates_omits_zero_offset_and_includes_limits(self) -> None:
        session = FakeSession([FakeResponse(200, {"ok": True, "result": []})])
        cfg = TelegramConfig(poll_timeout_seconds=3)
        client(session, cfg=cfg).get_updates(0)
        payload = session.calls[0]["json"]
        self.assertNotIn("offset", payload)
        self.assertEqual(payload["timeout"], 3)
        self.assertEqual(payload["limit"], 100)
        self.assertEqual(payload["allowed_updates"], ["message", "callback_query"])

    def test_delete_webhook_keeps_pending_updates(self) -> None:
        session = FakeSession([FakeResponse(200, {"ok": True, "result": True})])
        self.assertTrue(client(session).delete_webhook().ok)
        self.assertEqual(session.calls[0]["json"], {"drop_pending_updates": False})

    def test_rate_limit_with_short_retry_waits_once(self) -> None:
        sleeps: list[float] = []
        session = FakeSession([
            FakeResponse(429, {"ok": False, "description": "Too Many Requests",
                               "parameters": {"retry_after": 2}}),
            FakeResponse(200, {"ok": True, "result": True}),
        ])
        result = client(session, sleep=sleeps.append).send_message("hi")
        self.assertTrue(result.ok)
        self.assertEqual(sleeps, [2.0])
        self.assertEqual(len(session.calls), 2)

    def test_rate_limit_with_long_retry_does_not_wait(self) -> None:
        sleeps: list[float] = []
        session = FakeSession([
            FakeResponse(429, {"ok": False, "description": "Too Many Requests",
                               "parameters": {"retry_after": 30}}),
        ])
        result = client(session, sleep=sleeps.append).send_message("hi")
        self.assertFalse(result.ok)
        self.assertEqual(result.retry_after, 30)
        self.assertEqual(sleeps, [])
        self.assertEqual(len(session.calls), 1)

    def test_rate_limit_twice_gives_up(self) -> None:
        session = FakeSession([
            FakeResponse(429, {"ok": False, "description": "Too Many Requests",
                               "parameters": {"retry_after": 1}}),
            FakeResponse(429, {"ok": False, "description": "Too Many Requests",
                               "parameters": {"retry_after": 1}}),
        ])
        result = client(session).send_message("hi")
        self.assertFalse(result.ok)
        self.assertEqual(result.status, 429)
        self.assertEqual(len(session.calls), 2)

    def test_network_error_is_redacted(self) -> None:
        session = FakeSession([requests.ConnectionError(f"boom {TOKEN}")])
        result = client(session).send_message("hi")
        self.assertFalse(result.ok)
        self.assertNotIn(TOKEN, result.error or "")
        self.assertIn("REDACTED", result.error or "")

    def test_non_json_response_reports_status(self) -> None:
        class BadResponse:
            status_code = 502

            def json(self) -> Any:
                raise ValueError("html")

        session = FakeSession([BadResponse()])
        result = client(session).send_message("hi")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "HTTP 502")


class PollTests(unittest.TestCase):
    def setUp(self) -> None:
        self.deadline = datetime.now(timezone.utc) + timedelta(minutes=1)

    def test_poll_dispatches_only_authorized_and_advances_offset(self) -> None:
        updates = [
            message_update(10),
            message_update(11, sender=99),
            callback_update(12),
            "not-a-dict",
            message_update(14),
        ]
        store = FakeStore()
        handled: list[dict[str, Any]] = []
        session = FakeSession([FakeResponse(200, {"ok": True, "result": updates})])
        start, error = client(session).poll(store, handled.append, self.deadline)
        self.assertEqual(start, 0)
        self.assertIsNone(error)
        self.assertEqual([item["update_id"] for item in handled], [10, 12, 14])
        self.assertEqual(store.data["tg_offset"], 15)
        self.assertEqual(store.saves, 4)

    def test_poll_uses_persisted_offset(self) -> None:
        store = FakeStore(offset=50)
        session = FakeSession([FakeResponse(200, {"ok": True, "result": []})])
        start, error = client(session).poll(store, lambda _update: None, self.deadline)
        self.assertEqual(start, 50)
        self.assertIsNone(error)
        self.assertEqual(session.calls[0]["json"]["offset"], 50)
        self.assertEqual(store.data["tg_offset"], 50)

    def test_poll_failure_leaves_offset_alone(self) -> None:
        store = FakeStore(offset=7)
        session = FakeSession([FakeResponse(500, {"ok": False, "description": "bad"})])
        start, error = client(session).poll(store, lambda _update: None, self.deadline)
        self.assertEqual(start, 7)
        self.assertEqual(error, "bad")
        self.assertEqual(store.data["tg_offset"], 7)
        self.assertEqual(store.saves, 0)

    def test_poll_stops_at_deadline(self) -> None:
        store = FakeStore()
        handled: list[dict[str, Any]] = []
        session = FakeSession([FakeResponse(200, {"ok": True,
                                                  "result": [message_update(20)]})])
        past = datetime.now(timezone.utc) - timedelta(seconds=1)
        client(session).poll(store, handled.append, past)
        self.assertEqual(handled, [])
        self.assertEqual(store.data["tg_offset"], 0)


if __name__ == "__main__":
    unittest.main()
