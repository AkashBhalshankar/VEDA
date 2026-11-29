"""Shared server state: a lock around the assistant, an event feed for WebSocket clients, and the voice service."""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import asdict
from typing import Any

log = logging.getLogger("veda.hub")


class Hub:
    """Thread-safe event feed. Producers (voice thread, HTTP handlers) publish; each WebSocket reads `since(seq)`."""

    def __init__(self, maxlen: int = 200):
        self.lock = threading.RLock()  # one assistant call at a time (HTTP, WebSocket and voice share it)
        self._events: deque[tuple[int, dict]] = deque(maxlen=maxlen)
        self._seq = 0
        self._ev_lock = threading.Lock()
        self.voice_state = "off"

    @property
    def seq(self) -> int:
        return self._seq

    def publish(self, event: dict) -> None:
        with self._ev_lock:
            self._seq += 1
            self._events.append((self._seq, event))

    def since(self, seq: int) -> tuple[int, list[dict]]:
        with self._ev_lock:
            return self._seq, [e for s, e in self._events if s > seq]

    def set_voice_state(self, state: str) -> None:
        self.voice_state = state
        self.publish({"type": "voice_state", "state": state})


class VoiceService:
    """Runs the push-to-talk loop inside the server and reports to the HUD through the hub."""

    def __init__(self, hub: Hub, pipeline: Any, session: Any, hotkey: str, recorder: Any = None,
                 is_pressed: Any = None):
        self.hub, self.pipeline, self.session, self.hotkey = hub, pipeline, session, hotkey
        self.recorder, self.is_pressed = recorder, is_pressed
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="veda-voice", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _on_turn(self, turn: Any) -> None:
        data = asdict(turn)
        data["type"] = "voice_turn"
        self.hub.publish(data)

    def _run(self) -> None:
        from veda.voice.pipeline import run_loop

        try:
            if self.recorder is None or self.is_pressed is None:
                import keyboard

                from veda.voice.audio import Recorder

                self.recorder, self.is_pressed = Recorder(), keyboard.is_pressed
            run_loop(self.pipeline, self.session, self.recorder, self.is_pressed, self.hotkey,
                     show=lambda text: log.info("voice: %s", text.splitlines()[0] if text else ""),
                     read_typed=lambda prompt: "",  # in the HUD the user types in the chat box instead
                     should_stop=self._stop.is_set, on_state=self.hub.set_voice_state, on_turn=self._on_turn,
                     lock=self.hub.lock)
        except Exception:  # voice must never take the server down
            log.exception("voice service stopped")
        finally:
            self.hub.set_voice_state("off")
