"""Freigabe per Telegram: Vorschau senden, auf „Posten“ oder „Verwerfen“ warten."""
from __future__ import annotations

import json
import logging
import secrets
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)


class TelegramApprover:
    def __init__(self, token: str, chat_id: str):
        self.api = f"https://api.telegram.org/bot{token}"
        self.chat_id = str(chat_id)

    def _call(self, method: str, http_timeout: int = 30, files=None, **data) -> dict:
        r = requests.post(f"{self.api}/{method}", data=data, files=files, timeout=http_timeout)
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram {method}: {body}")
        return body["result"]

    def send(self, text: str) -> None:
        self._call("sendMessage", chat_id=self.chat_id, text=text[:4096], disable_web_page_preview="true")

    def _send_images(self, images: list[Path]) -> None:
        files, media = {}, []
        for i, p in enumerate(images[:10]):
            files[f"img{i}"] = (p.name, p.read_bytes(), "image/jpeg")
            media.append({"type": "photo", "media": f"attach://img{i}"})
        self._call("sendMediaGroup", http_timeout=120, files=files, chat_id=self.chat_id, media=json.dumps(media))

    def send_preview(self, images: list[Path], caption: str, report: str) -> None:
        """Nur Vorschau schicken: Bilder + Caption zum Kopieren + Prüfbericht. Kein Posten."""
        self._send_images(images)
        self.send(caption)
        self.send("— Prüfbericht —\n" + report)

    def _drain(self) -> int:
        """Alte Updates überspringen, damit kein alter Klick zählt."""
        updates = self._call("getUpdates", offset=-1, timeout=0)
        return updates[-1]["update_id"] + 1 if updates else 0

    def request_approval(self, images: list[Path], caption: str, report: str, timeout_min: int) -> bool:
        offset = self._drain()
        nonce = secrets.token_hex(4)

        self._send_images(images)

        keyboard = {"inline_keyboard": [[{"text": "✅ Posten", "callback_data": f"ok:{nonce}"},
                                         {"text": "🗑 Verwerfen", "callback_data": f"no:{nonce}"}]]}
        msg = self._call("sendMessage", chat_id=self.chat_id,
                         text=f"{caption}\n\n— Prüfbericht —\n{report}"[:4096],
                         reply_markup=json.dumps(keyboard), disable_web_page_preview="true")

        deadline = time.time() + timeout_min * 60
        decision = None
        while decision is None and time.time() < deadline:
            try:
                updates = self._call("getUpdates", http_timeout=70, offset=offset, timeout=50,
                                     allowed_updates='["callback_query"]')
            except requests.RequestException as exc:
                log.warning("Telegram-Polling: %s", exc)
                time.sleep(5)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                cq = u.get("callback_query")
                if not cq or str(cq["message"]["chat"]["id"]) != self.chat_id:
                    continue
                action, _, n = cq.get("data", "").partition(":")
                if n != nonce:
                    continue
                self._call("answerCallbackQuery", callback_query_id=cq["id"])
                decision = action == "ok"

        self._call("editMessageReplyMarkup", chat_id=self.chat_id, message_id=msg["message_id"],
                   reply_markup=json.dumps({"inline_keyboard": []}))
        if decision is None:
            self.send("⏰ Keine Antwort, der Post wird heute nicht veröffentlicht.")
            return False
        self.send("👍 Wird veröffentlicht …" if decision else "🗑 Verworfen.")
        return decision
