"""Telegram Bot API (free): send messages, and read commands sent to the bot."""

from __future__ import annotations

import html
import logging
import time

import requests

from stocksage.config import config

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4000


def esc(text) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def _call(method: str, payload: dict, timeout: float = 15) -> dict | None:
    if not config.telegram_token:
        return None
    for attempt in range(3):
        try:
            resp = requests.post(API.format(token=config.telegram_token, method=method), json=payload,
                                 timeout=timeout)
            data = resp.json()
            if resp.status_code == 429:
                time.sleep(min(30, data.get("parameters", {}).get("retry_after", 5)))
                continue
            if not data.get("ok"):
                log.warning("Telegram %s error: %s", method, str(data)[:200])
                return None
            return data
        except (requests.RequestException, ValueError) as e:
            log.warning("Telegram %s failed (attempt %d): %s", method, attempt + 1, e)
            time.sleep(2 * (attempt + 1))
    return None


def send(text: str, chat_id: str | None = None) -> int | None:
    """Send an HTML message. Returns Telegram message_id, or None."""
    chat_id = chat_id or config.telegram_chat_id
    if not (config.telegram_token and chat_id):
        return None
    if len(text) > MAX_LEN:
        text = text[: MAX_LEN - 20] + "\n…(truncated)"
    data = _call("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                 "link_preview_options": {"is_disabled": True}})
    return data["result"]["message_id"] if data else None


def bot_info() -> dict | None:
    data = _call("getMe", {})
    return data["result"] if data else None


def get_updates(offset: int | None, timeout: int = 25) -> list[dict]:
    data = _call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message"]},
                 timeout=timeout + 10)
    return data["result"] if data else []
