"""The assistant: router first, LLM fallback, and the approval conversation (yes / confirm again / no / undo)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from veda.agent.graph import LlmAgent
from veda.agent.registry import Registry
from veda.agent.router import is_compound, route
from veda.auto.macros import macro_name
from veda.persona import smalltalk
from veda.safety import Safety

log = logging.getLogger("veda.assistant")

HELP = ("Try: \"what's eating my disk?\", \"clean junk\", \"find duplicates in D:\\\\\", \"old files\", "
        "\"system health\", \"top processes\", \"startup apps\", \"kill notepad\", then \"yes, do it\" or "
        "\"undo that\".")



def run_name(text: str) -> str:
    """'run the morning setup routine' -> 'morning setup'."""
    t = re.sub(r"^\W*(please\s+)?(run|play|replay|do|start|delete|remove|forget)\b|\b(my|the|a|macro|routine|taught|"
               r"called|named|please)\b", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" .!?").lower()


@dataclass
class Reply:
    text: str
    intent: str | None = None
    proposal: dict | None = None
    data: Any = None
    needs_second_confirm: bool = False
    streamed: list = field(default_factory=list)  # sentences already delivered while the reply was being written


@dataclass
class Session:
    """Per-conversation state: the proposal waiting for approval."""

    pending: int | None = None
    history: list[tuple[str, str]] = field(default_factory=list)


class Assistant:
    def __init__(self, cfg: dict, safety: Safety | None = None, registry: Registry | None = None,
                 llm: Any = None):
        self.cfg = cfg
        self.safety = safety or Safety(cfg)
        self.registry = registry or Registry(cfg, self.safety)
        self.llm = llm if llm is not None else LlmAgent(cfg, self.registry)
        self.registry.on_model_change = self._reset_llm
        self.on_ui = None  # called with {'type': 'navigate', 'screen': ...} so the HUD shows the right screen

    def _show_screen(self, reply: "Reply") -> None:
        from veda.api.panels import SCREEN_FOR

        if not self.on_ui:
            return
        if reply.proposal:  # an approval card appears on every screen; the screen itself stays where it is
            self.on_ui({"type": "proposal", "id": reply.proposal.get("id")})
            return
        screen = SCREEN_FOR.get(reply.intent or "")
        if screen and self.cfg["hud"].get("auto_screen", True):
            self.on_ui({"type": "navigate", "screen": screen})

    def _reset_llm(self) -> None:
        """After a model switch the language-model graph is rebuilt on the next question."""
        if hasattr(self.llm, "reset"):
            self.llm.reset()
        elif hasattr(self.llm, "_graph"):
            self.llm._graph = None

    def handle(self, text: str, session: Session, on_sentence=None) -> Reply:
        """Answer one message. With `on_sentence`, a conversational reply is delivered sentence by sentence while it
        is written (`reply.streamed` lists them), so it can be spoken at once."""
        reply = self._handle(text, session, on_sentence)
        self._show_screen(reply)
        session.history = (session.history + [(text, reply.text)])[-20:]
        self.registry.history.add(text, reply.text, reply.intent)
        log.info("chat intent=%s pending=%s", reply.intent, session.pending)
        return reply

    META = ("confirm", "confirm_again", "cancel", "undo", "smalltalk", "macro_record", "macro_stop", "macro_run",
            "macro_list", "macro_delete")

    def dictating(self) -> bool:
        dic = getattr(self.registry, "dictation", None)
        return bool(dic and dic.active)

    def _handle(self, text: str, session: Session, on_sentence=None) -> Reply:
        if self.dictating():  # everything said is typed into the focused window, nothing is interpreted
            said, kind, data = self.registry.dictation.feed(text)
            return Reply(said, kind, data=data)
        intent = route(text)
        name = intent.name if intent else None
        tool = self.registry.tools.get(name) if name else None
        if tool is not None and tool.llm and self.cfg.get("agent", {}).get("code_mode") and is_compound(text):
            intent, name = None, None  # several requests in one: let Code Mode do all the steps, not just the first
        macros = self.registry.auto.macros
        stop_words = r"\b(stop|finish|end|done|save)\b.*\brecording\b"
        if macros.recording and name == "desktop" and re.search(stop_words, text, re.I):
            name = "macro_stop"  # while teaching a routine, "stop recording" ends the routine, not the camera
        if macros.recording and name not in self.META and text.strip():
            macros.add(text)  # teach by doing: the step is remembered and also carried out now
        if name and name.startswith("macro_"):
            return self._macro(name, text, session)
        if name == "telegram_status":
            bot = getattr(self.registry.auto, "telegram", None)
            return Reply(bot.status() if bot else "The Telegram bot is off (telegram.enabled in veda.yaml).", name)
        if name in ("confirm", "confirm_again"):
            return self._approve(session, second=(name == "confirm_again"), intent=name)
        if name == "cancel":
            if session.pending is None:
                return Reply("Okay.", name)
            out = self.safety.reject(session.pending)
            session.pending = None
            return Reply(out.message, name)
        if name == "undo":
            out = self.safety.undo()
            return Reply(out.message, name, data=out.to_dict())
        if name == "help":
            return Reply(HELP, name)
        if name == "smalltalk":
            return self._smalltalk(intent.args["kind"], session)
        if intent is not None:
            return self._tool_reply(name, self.registry.call(name, intent.args), session)
        plug = self.registry.plugin_intent(text)
        if plug is not None:
            return self._tool_reply(plug[0], self.registry.call(plug[0], plug[1]), session)
        return self._llm(text, session, on_sentence)

    def _macro(self, name: str, text: str, session: Session) -> Reply:
        macros = self.registry.auto.macros
        if name == "macro_record":
            return Reply(macros.start(macro_name(text)), name)
        if name == "macro_stop":
            return Reply(macros.stop(), name)
        if name == "macro_list":
            return Reply(macros.listing(), name)
        target = run_name(text)
        if name == "macro_delete":
            return Reply(macros.delete(target), name)
        steps = macros.get(target)
        if steps is None:
            return Reply(f"I don't have a routine called '{target}'. " + macros.listing(), name)
        lines = []
        for i, step in enumerate(steps, 1):
            reply = self.handle(step, session)
            first = reply.text.strip().splitlines()[0][:90] if reply.text.strip() else ""
            lines.append(f"{i}. {step} -> {first}")
            if reply.proposal:  # a safety approval is needed: the routine waits for your yes
                lines.append(f"Stopped at step {i}: it needs your approval. Say yes to continue, then run the "
                             "routine again for the remaining steps.")
                break
        return Reply(f"Ran '{target}':" + chr(10) + chr(10).join(lines), name)

    def _smalltalk(self, kind: str, session: Session) -> Reply:
        """Instant in-character replies (no LLM wait on a CPU-only laptop); rotates phrasing for variety."""
        text = smalltalk(self.cfg, kind, len(session.history))
        return Reply(text, "smalltalk", data={"kind": kind})

    def approve(self, action_id: int, session: Session, second: bool = False) -> Reply:
        """Approve a specific proposal (web button)."""
        session.pending = action_id
        return self._approve(session, second, "confirm_again" if second else "confirm")

    def _approve(self, session: Session, second: bool, intent: str) -> Reply:
        if session.pending is None:
            return Reply("Nothing is waiting for approval.", intent)
        out = self.safety.apply(session.pending, second_confirm=second)
        if not out.needs_second_confirm:
            session.pending = None
        return Reply(out.message, intent, data=out.to_dict(), needs_second_confirm=out.needs_second_confirm)

    def _tool_reply(self, name: str, result, session: Session) -> Reply:
        prop = result.proposal
        if prop is not None and prop.status == "proposed":
            if session.pending is not None and session.pending != prop.id:
                self.safety.reject(session.pending)  # only one open proposal per conversation
            session.pending = prop.id
        return Reply(result.text, name, prop.to_dict() if prop else None, result.data)

    def _llm(self, text: str, session: Session, on_sentence=None) -> Reply:
        self.registry.last_proposal = None
        spoken: list[str] = []
        sink = on_sentence
        try:
            if sink is not None and hasattr(self.llm, "is_chat") and self.llm.is_chat(text):
                answer = self.llm.run(text, session.history, on_sentence=lambda s: (spoken.append(s), sink(s)))
            else:
                answer = self.llm.run(text, session.history)
        except Exception as exc:  # Ollama down, timeout, bad tool call
            log.warning("LLM fallback failed: %s", exc)
            return Reply("I couldn't reach the language model (is Ollama running?). " + HELP, "llm_error")
        prop = self.registry.last_proposal
        if prop is not None:
            if session.pending is not None and session.pending != prop.id:
                self.safety.reject(session.pending)
            session.pending = prop.id
            answer = prop.summary()  # always show the exact dry run, not the model's paraphrase
        return Reply(answer, "llm", prop.to_dict() if prop else None, streamed=spoken)
