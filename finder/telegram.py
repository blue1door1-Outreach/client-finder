from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import requests

from .redaction import redact
from .settings import TelegramConfig

API = "https://api.telegram.org"


@dataclass(slots=True)
class TelegramResult:
    ok: bool
    result: Any = None
    error: str | None = None
    status: int | None = None
    retry_after: int | None = None


def is_authorized_message(update: dict[str, Any], chat_id: int) -> bool:
    message = update.get("message") or {}
    sender = message.get("from") or {}
    chat = message.get("chat") or {}
    return bool(chat_id) and sender.get("id") == chat_id and chat.get("id") == chat_id


def is_authorized_callback(update: dict[str, Any], chat_id: int) -> bool:
    callback = update.get("callback_query") or {}
    sender = callback.get("from") or {}
    message = callback.get("message") or {}
    chat = message.get("chat") or {}
    return bool(chat_id) and sender.get("id") == chat_id and chat.get("id") == chat_id


class TelegramClient:
    def __init__(self, token: str, chat_id: int, cfg: TelegramConfig,
                 session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.token = token
        self.chat_id = int(chat_id)
        self.cfg = cfg
        self.session = session or requests.Session()
        self.sleep = sleep

    def call(self, method: str, payload: dict[str, Any]) -> TelegramResult:
        url = f"{API}/bot{self.token}/{method}"
        for attempt in range(2):
            try:
                response = self.session.post(url, json=payload, timeout=20)
            except requests.RequestException as exc:
                return TelegramResult(False, error=redact(f"{type(exc).__name__}: {exc}", [self.token]))
            try:
                body = response.json()
            except ValueError:
                return TelegramResult(False, error=f"HTTP {response.status_code}", status=response.status_code)
            if body.get("ok"):
                return TelegramResult(True, result=body.get("result"), status=response.status_code)
            error = str(body.get("description") or f"HTTP {response.status_code}")
            params = body.get("parameters") or {}
            retry_after = params.get("retry_after")
            if response.status_code == 429 and isinstance(retry_after, int) and retry_after <= 5 and attempt == 0:
                self.sleep(retry_after)
                continue
            return TelegramResult(False, error=redact(error, [self.token]),
                                  status=response.status_code, retry_after=retry_after)
        return TelegramResult(False, error="telegram retry exhausted")

    def delete_webhook(self) -> TelegramResult:
        return self.call("deleteWebhook", {"drop_pending_updates": False})

    def get_updates(self, offset: int) -> TelegramResult:
        payload: dict[str, Any] = {
            "timeout": self.cfg.poll_timeout_seconds,
            "limit": 100,
            "allowed_updates": list(self.cfg.allowed_updates),
        }
        if offset:
            payload["offset"] = offset
        return self.call("getUpdates", payload)

    def send_message(self, text: str, reply_markup: dict[str, Any] | None = None,
                     parse_mode: str | None = None, chat_id: int | None = None) -> TelegramResult:
        payload: dict[str, Any] = {"chat_id": chat_id or self.chat_id, "text": text,
                                   "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if parse_mode:
            payload["parse_mode"] = parse_mode
        return self.call("sendMessage", payload)

    def edit_message(self, message_id: int, text: str, reply_markup: dict[str, Any] | None = None,
                     parse_mode: str | None = None) -> TelegramResult:
        payload: dict[str, Any] = {"chat_id": self.chat_id, "message_id": message_id, "text": text}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if parse_mode:
            payload["parse_mode"] = parse_mode
        return self.call("editMessageText", payload)

    def answer_callback(self, callback_id: str, text: str | None = None) -> TelegramResult:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        return self.call("answerCallbackQuery", payload)

    def poll(self, store: Any, handler: Callable[[dict[str, Any]], None],
             deadline: datetime) -> tuple[int, str | None]:
        offset = int(store.data.get("tg_offset", 0))
        result = self.get_updates(offset)
        if not result.ok:
            return offset, result.error or "getUpdates failed"
        updates = result.result if isinstance(result.result, list) else []
        processed = 0
        for update in updates:
            if datetime.now(deadline.tzinfo) >= deadline:
                break
            if not isinstance(update, dict):
                continue
            if "message" in update and is_authorized_message(update, self.chat_id):
                handler(update)
            elif "callback_query" in update and is_authorized_callback(update, self.chat_id):
                handler(update)
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                store.data["tg_offset"] = update_id + 1
                store.save()
            processed += 1
        return offset, None
