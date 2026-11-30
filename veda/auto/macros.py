"""Macro recorder: 'teach it a routine' by doing it once, replay it by name. A macro is just a list of the
things you said; replaying runs them through the normal assistant, so every safety approval still applies."""

from __future__ import annotations

import json
import re

from veda import db

MAX_STEPS = 20
_NAME = re.compile(r"\b(?:called|named|name it|macro|routine)\s+(?:the\s+|my\s+)?[\"']?(?P<n>\w[\w \-]{0,30}?)[\"']?"
                   r"\s*(?:routine|macro)?\W*$", re.I)
_FILLER = re.compile(r"\b(a|an|the|my|please|routine|macro|recording|record|new|run|play|replay|do|start|called|named|name|it)\b", re.I)  # noqa: E501


def macro_name(text: str) -> str:
    m = _NAME.search(text.strip())
    name = m.group("n") if m else ""
    return re.sub(r"\s+", " ", _FILLER.sub(" ", name)).strip().lower()


class Macros:
    def __init__(self, cfg: dict):
        self.db = cfg["paths"]["db_file"]
        self.recording: str | None = None
        self.steps: list[str] = []

    def _all(self) -> dict[str, list[str]]:
        try:
            return json.loads(db.get_setting(self.db, "macros") or "{}")
        except ValueError:
            return {}

    def _save(self, data: dict) -> None:
        db.set_setting(self.db, "macros", json.dumps(data))

    def names(self) -> list[str]:
        return sorted(self._all())

    def get(self, name: str) -> list[str] | None:
        data = self._all()
        key = name.strip().lower()
        if key in data:
            return data[key]
        hits = [k for k in data if key and (key in k or k in key)]
        return data[hits[0]] if len(hits) == 1 else None

    def start(self, name: str) -> str:
        if not name:
            return "What should I call it? For example: 'teach you a routine called morning setup'."
        self.recording, self.steps = name, []
        return (f"Recording '{name}'. Do the steps now, as you normally would; I'll remember what you say. "
                "Say 'stop recording' when you're done.")

    def add(self, text: str) -> None:
        if self.recording and len(self.steps) < MAX_STEPS and text.strip():
            self.steps.append(text.strip())

    def stop(self, keep: bool = True) -> str:
        if not self.recording:
            return "I wasn't recording anything."
        name, steps, self.recording, self.steps = self.recording, self.steps, None, []
        if not keep:
            return f"Dropped the recording '{name}'."
        if not steps:
            return f"'{name}' had no steps, so I didn't save it."
        data = self._all()
        data[name] = steps
        self._save(data)
        return f"Saved the routine '{name}' with {len(steps)} step{'s' if len(steps) != 1 else ''}. Say 'run {name}'."

    def delete(self, name: str) -> str:
        data = self._all()
        key = name.strip().lower()
        if key not in data:
            return f"I don't have a routine called '{name}'."
        del data[key]
        self._save(data)
        return f"Deleted the routine '{key}'."

    def listing(self) -> str:
        data = self._all()
        if not data:
            return "No taught routines yet. Say 'teach you a routine called <name>'."
        return "Taught routines:\n" + "\n".join(f"  {n}: {' -> '.join(s)}"[:200] for n, s in sorted(data.items()))
