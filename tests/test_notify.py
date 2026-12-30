import unittest
from typing import Any

from finder.cards import Card, split_text
from finder.notify import TelegramNotifier
from finder.telegram import TelegramResult

OK = TelegramResult(True, {"message_id": 7})


class FakeClient:
    def __init__(self, send: list[TelegramResult] | None = None,
                 edit: list[TelegramResult] | None = None) -> None:
        self.send_results = list(send or [])
        self.edit_results = list(edit or [])
        self.sent: list[tuple[str, Any, Any]] = []
        self.edited: list[tuple[Any, str, Any, Any]] = []

    def send_message(self, text: str, reply_markup: dict | None = None,
                     parse_mode: str | None = None) -> TelegramResult:
        self.sent.append((text, reply_markup, parse_mode))
        return self.send_results.pop(0) if self.send_results else OK

    def edit_message(self, message_id: int, text: str, reply_markup: dict | None = None,
                     parse_mode: str | None = None) -> TelegramResult:
        self.edited.append((message_id, text, reply_markup, parse_mode))
        return self.edit_results.pop(0) if self.edit_results else OK


def card() -> Card:
    return Card(job_id="job1", html="<b>Title</b>", plain="Title",
                reply_markup={"inline_keyboard": []})


class SendCardTests(unittest.TestCase):
    def test_html_success(self) -> None:
        client = FakeClient()
        result = TelegramNotifier(client).send_card(card())
        self.assertTrue(result.ok)
        self.assertEqual(result.message_id, 7)
        self.assertFalse(result.used_fallback)
        self.assertEqual(client.sent, [("<b>Title</b>", {"inline_keyboard": []}, "HTML")])

    def test_parse_error_falls_back_to_plain(self) -> None:
        client = FakeClient(send=[
            TelegramResult(False, error="Bad Request: can't parse entities"),
            TelegramResult(True, {"message_id": 9}),
        ])
        long_card = Card(job_id="job1", html="<b>T</b>", plain="one two three",
                         reply_markup={"inline_keyboard": []})
        result = TelegramNotifier(client, max_chars=8).send_card(long_card)
        self.assertTrue(result.ok)
        self.assertTrue(result.used_fallback)
        self.assertEqual(result.message_id, 9)
        self.assertEqual(client.sent[0][2], "HTML")
        self.assertIsNone(client.sent[1][2])
        self.assertEqual(client.sent[1][1], {"inline_keyboard": []})
        self.assertIsNone(client.sent[2][1])

    def test_other_error_does_not_fall_back(self) -> None:
        client = FakeClient(send=[TelegramResult(False, error="Forbidden: bot was blocked")])
        result = TelegramNotifier(client).send_card(card())
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Forbidden: bot was blocked")
        self.assertEqual(len(client.sent), 1)

    def test_text_is_split_and_markup_only_on_first_chunk(self) -> None:
        client = FakeClient()
        result = TelegramNotifier(client, max_chars=5).send_text("one two three")
        self.assertTrue(result.ok)
        self.assertTrue(result.used_fallback)
        self.assertGreater(len(client.sent), 1)
        self.assertTrue(all(len(item[0]) <= 5 for item in client.sent))
        self.assertEqual(" ".join(item[0] for item in client.sent), "one two three")
        self.assertTrue(all(item[1] is None for item in client.sent))
        self.assertTrue(all(item[2] is None for item in client.sent))


class EditCardTests(unittest.TestCase):
    def test_missing_message_id_sends_new_card(self) -> None:
        client = FakeClient()
        result = TelegramNotifier(client).edit_card(None, card())
        self.assertTrue(result.ok)
        self.assertEqual(len(client.edited), 0)
        self.assertEqual(len(client.sent), 1)

    def test_html_not_modified_counts_as_success(self) -> None:
        client = FakeClient(edit=[TelegramResult(False, error="Bad Request: message is not modified")])
        result = TelegramNotifier(client).edit_card(5, card())
        self.assertTrue(result.ok)
        self.assertFalse(result.used_fallback)
        self.assertEqual(client.edited[0][3], "HTML")

    def test_html_failure_retries_plain(self) -> None:
        client = FakeClient(edit=[
            TelegramResult(False, error="Bad Request: can't parse entities"),
            TelegramResult(True, {"message_id": 5}),
        ])
        result = TelegramNotifier(client).edit_card(5, card())
        self.assertTrue(result.ok)
        self.assertTrue(result.used_fallback)
        self.assertIsNone(client.edited[1][3])

    def test_double_edit_failure_sends_new_card(self) -> None:
        client = FakeClient(edit=[
            TelegramResult(False, error="message to edit not found"),
            TelegramResult(False, error="message to edit not found"),
        ])
        result = TelegramNotifier(client).edit_card(5, card())
        self.assertTrue(result.ok)
        self.assertEqual(len(client.sent), 1)


class SplitTests(unittest.TestCase):
    def test_short_text_and_validation(self) -> None:
        self.assertEqual(split_text("hello", 10), ["hello"])
        with self.assertRaises(ValueError):
            split_text("hello", 0)

    def test_prefers_newline_then_space(self) -> None:
        self.assertEqual(split_text("one two\nthree four", 12), ["one two", "three four"])
        chunks = split_text("alpha beta gamma", 9)
        self.assertEqual(chunks, ["alpha", "beta", "gamma"])

    def test_hard_cut_when_no_separator(self) -> None:
        self.assertEqual(split_text("abcdefghij", 4), ["abcd", "efgh", "ij"])


if __name__ == "__main__":
    unittest.main()
