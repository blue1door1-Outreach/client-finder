from __future__ import annotations

from dataclasses import dataclass

from .cards import Card, split_text
from .telegram import TelegramClient, TelegramResult


@dataclass(slots=True)
class SendResult:
    ok: bool
    message_id: int | None = None
    error: str | None = None
    used_fallback: bool = False


class ConsoleNotifier:
    def send_card(self, card: Card) -> SendResult:
        print(card.plain)
        return SendResult(True)

    def send_text(self, text: str) -> SendResult:
        print(text)
        return SendResult(True)

    def edit_card(self, message_id: int | None, card: Card) -> SendResult:
        print(card.plain)
        return SendResult(True)


class TelegramNotifier:
    def __init__(self, client: TelegramClient, max_chars: int = 4096) -> None:
        self.client = client
        self.max_chars = max_chars

    def send_card(self, card: Card) -> SendResult:
        if len(card.html) <= self.max_chars:
            result = self.client.send_message(card.html, card.reply_markup, "HTML")
            if result.ok:
                return SendResult(True, self._message_id(result))
            if "parse" not in (result.error or "").casefold() and "entit" not in (result.error or "").casefold():
                return SendResult(False, error=result.error)
        return self._send_plain_chunks(card.plain, card.reply_markup)

    def send_text(self, text: str) -> SendResult:
        return self._send_plain_chunks(text, None)

    def edit_card(self, message_id: int | None, card: Card) -> SendResult:
        if not message_id:
            return self.send_card(card)
        result = self.client.edit_message(message_id, card.html, card.reply_markup, "HTML")
        if result.ok or "not modified" in (result.error or "").casefold():
            return SendResult(True, message_id)
        plain = self.client.edit_message(message_id, card.plain, card.reply_markup, None)
        if plain.ok or "not modified" in (plain.error or "").casefold():
            return SendResult(True, message_id, used_fallback=True)
        return self.send_card(card)

    def _send_plain_chunks(self, text: str, reply_markup: dict | None) -> SendResult:
        chunks = split_text(text, self.max_chars)
        first_id: int | None = None
        for index, chunk in enumerate(chunks):
            result = self.client.send_message(chunk, reply_markup if index == 0 else None, None)
            if not result.ok:
                return SendResult(False, first_id, result.error, used_fallback=True)
            if first_id is None:
                first_id = self._message_id(result)
        return SendResult(True, first_id, used_fallback=True)

    @staticmethod
    def _message_id(result: TelegramResult) -> int | None:
        if isinstance(result.result, dict) and isinstance(result.result.get("message_id"), int):
            return result.result["message_id"]
        return None
