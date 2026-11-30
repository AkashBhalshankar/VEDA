"""Shared server state: a lock around the assistant, an event feed for WebSocket clients, and the voice service."""

from __future__ import annotations

import json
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
        self.muted = False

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


    def set_muted(self, muted: bool) -> bool:
        """Mute / unmute the microphone (VEDA hears nothing while muted)."""
        self.muted = bool(muted)
        log.info("microphone %s", "muted" if self.muted else "unmuted")
        self.publish({"type": "mute", "muted": self.muted})
        return self.muted

    def toggle_mute(self) -> bool:
        return self.set_muted(not self.muted)


class Notifier:
    """Delivers reminders and focus-timer messages: an event for the HUD and (optionally) a spoken line."""

    def __init__(self, hub: Hub, cfg: dict, productivity: Any, speak: Any = None):
        self.hub, self.cfg, self.prod, self.speak = hub, cfg, productivity, speak
        self.forward: Any = None  # e.g. the Telegram bot

    def __call__(self, kind: str, text: str, data: dict) -> None:
        from veda import persona

        self.hub.publish({"type": kind, "text": text, **data})
        if self.forward is not None:
            try:
                self.forward(text)
            except Exception:  # the phone is optional; the HUD and voice still work
                log.exception("could not forward %s", kind)
        if kind == "reminder" and data.get("id") is not None:
            self.prod.last_reminder_id = data["id"]
        if self.speak is not None and self.cfg["voice"].get("speak", True):
            line = (persona.line(self.cfg, "reminder") + text) if kind == "reminder" else text
            try:
                self.speak(line)
            except Exception:  # no audio device / voice model: the HUD still shows it
                log.exception("could not speak %s", kind)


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
        try:  # card data may hold paths or dates; keep only what the screen can show, and not too much of it
            safe = json.loads(json.dumps(data.get("data"), default=str))
            data["data"] = safe if len(json.dumps(safe)) < 60000 else None
        except (TypeError, ValueError):
            data["data"] = None
        self.hub.publish(data)

    def _run(self) -> None:
        from veda.voice.pipeline import run_loop

        try:
            if self.is_pressed is None:
                import keyboard

                self.is_pressed = keyboard.is_pressed
            from veda.voice.mic import set_input_level

            set_input_level(self.pipeline.opts.get("mic_level"))
            if self.pipeline.opts.get("start_muted"):
                self.hub.set_muted(True)
            if (self.pipeline.opts.get("wake") or {}).get("enabled"):
                self._run_wake()
                return
            if self.recorder is None:
                from veda.voice.audio import Recorder

                self.recorder = Recorder()
            run_loop(self.pipeline, self.session, self.recorder, self.is_pressed, self.hotkey,
                     show=lambda text: log.info("voice: %s", text.splitlines()[0] if text else ""),
                     read_typed=lambda prompt: "",  # in the HUD the user types in the chat box instead
                     should_stop=self._stop.is_set, on_state=self.hub.set_voice_state, on_turn=self._on_turn,
                     lock=self.hub.lock)
        except Exception:  # voice must never take the server down
            log.exception("voice service stopped")
        finally:
            self.hub.set_voice_state("off")

    def _run_wake(self) -> None:
        """Hands-free mode: always listening for the wake phrase (push-to-talk still works)."""
        from veda.voice.wake import MicStream, run_wake_loop

        mic = self.recorder if hasattr(self.recorder, "read") else MicStream()
        try:
            run_wake_loop(self.pipeline, self.session, mic, self.is_pressed, self.hotkey,
                          show=lambda text: log.info("voice: %s", text.splitlines()[0] if text else ""),
                          should_stop=self._stop.is_set, on_state=self.hub.set_voice_state, on_turn=self._on_turn,
                          on_heard=lambda text, woke: self.hub.publish({"type": "heard", "text": text, "woke": woke}),
                          lock=self.hub.lock, is_muted=lambda: self.hub.muted,
                          mute_hotkey=str((self.pipeline.cfg.get("hotkeys") or {}).get("mute") or ""),
                          toggle_mute=self.hub.toggle_mute)
        finally:
            if hasattr(mic, "close"):
                mic.close()
