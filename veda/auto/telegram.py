"""Telegram bot: talk to VEDA from your phone and get notices there. Free; you create the bot with @BotFather.

Safety: only the one chat id you put in veda.yaml is answered. Approvals (yes / undo) from the phone are refused
unless telegram.allow_actions is true, so a stolen phone cannot delete things. The token never goes in the logs.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

import httpx

from veda.agent.router import route

log = logging.getLogger("veda.telegram")
logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines contain the bot token
API = "https://api.telegram.org"
APPROVALS = ("confirm", "confirm_again", "undo")


class TelegramBot:
    def __init__(self, cfg: dict, handle: Callable[[str], str], http: Callable | None = None):
        self.opts = cfg.get("telegram") or {}
        self.handle, self._http = handle, http or self._real_http
        self.token = str(self.opts.get("token") or os.environ.get("VEDA_TELEGRAM_TOKEN", "")).strip()
        self.chat_id = int(self.opts.get("chat_id") or 0)
        self.offset = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._told: set[int] = set()

    @property
    def enabled(self) -> bool:
        return bool(self.opts.get("enabled")) and bool(self.token)

    def status(self) -> str:
        if not self.opts.get("enabled"):
            return ("The Telegram bot is off. Create a bot with @BotFather, then set telegram.enabled, telegram.token "
                    "and telegram.chat_id in veda.yaml (message the bot once to learn your chat id).")
        if not self.token:
            return "Telegram is enabled but there is no token (telegram.token or env VEDA_TELEGRAM_TOKEN)."
        if not self.chat_id:
            return "The Telegram bot is running; message it once and it will tell you your chat id for veda.yaml."
        return ("The Telegram bot is running for your chat" + ("; approvals from the phone are allowed."
                if self.opts.get("allow_actions") else "; approvals (yes / undo) must be done at the PC."))

    # ---- network ----------------------------------------------------------------------------------

    def _real_http(self, method: str, params: dict) -> dict:
        r = httpx.post(f"{API}/bot{self.token}/{method}", json=params, timeout=float(params.get("timeout", 0)) + 15)
        r.raise_for_status()
        return r.json()

    def send(self, text: str, chat_id: int | None = None) -> None:
        target = chat_id or self.chat_id
        if not target or not text:
            return
        for i in range(0, len(text), 3500):
            try:
                self._http("sendMessage", {"chat_id": target, "text": text[i:i + 3500]})
            except Exception as exc:  # no internet: the notice is still on the HUD
                log.warning("telegram send failed: %s", type(exc).__name__)
                return

    def notify(self, text: str) -> None:
        """A VEDA notice (reminder, finished report) forwarded to the phone."""
        if self.enabled and self.opts.get("forward_notices", True):
            self.send(text)

    # ---- receiving --------------------------------------------------------------------------------

    def process(self, update: dict) -> None:
        msg = update.get("message") or {}
        text, chat = (msg.get("text") or "").strip(), (msg.get("chat") or {}).get("id")
        if not text or chat is None:
            return
        if not self.chat_id:  # not set up yet: tell the owner their id, do nothing else
            if chat not in self._told:
                self._told.add(chat)
                self.send(f"Hello. Your chat id is {chat}. Put it in veda.yaml as telegram.chat_id and restart VEDA; "
                          "until then I will not run any commands.", chat)
            return
        if chat != self.chat_id:
            log.warning("telegram: ignored a message from an unknown chat")
            return
        intent = route(text)
        if intent and intent.name in APPROVALS and not self.opts.get("allow_actions"):
            self.send("For safety, approvals and undo only work at the PC (telegram.allow_actions is off).")
            return
        try:
            reply = self.handle(text)
        except Exception:
            log.exception("telegram: handling failed")
            reply = "Something went wrong on my side."
        self.send(reply)

    def poll_once(self) -> int:
        data = self._http("getUpdates", {"offset": self.offset, "timeout": 20, "allowed_updates": ["message"]})
        n = 0
        for upd in data.get("result", []):
            self.offset = max(self.offset, int(upd["update_id"]) + 1)
            self.process(upd)
            n += 1
        return n

    def start(self) -> bool:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="veda-telegram", daemon=True)
        self._thread.start()
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:  # offline or Telegram hiccup: wait and try again
                log.info("telegram poll failed: %s", type(exc).__name__)
                self._stop.wait(10)

    def stop(self) -> None:
        self._stop.set()
