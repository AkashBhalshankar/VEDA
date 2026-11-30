"""The assistant: router first, LLM fallback, and the approval conversation (yes / confirm again / no / undo)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from veda.agent.graph import LlmAgent
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.persona import smalltalk
from veda.safety import Safety

log = logging.getLogger("veda.assistant")

HELP = ("Try: \"what's eating my disk?\", \"clean junk\", \"find duplicates in D:\\\\\", \"old files\", "
        "\"system health\", \"top processes\", \"startup apps\", \"kill notepad\", then \"yes, do it\" or "
        "\"undo that\".")



@dataclass
class Reply:
    text: str
    intent: str | None = None
    proposal: dict | None = None
    data: Any = None
    needs_second_confirm: bool = False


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

    def _reset_llm(self) -> None:
        """After a model switch the language-model graph is rebuilt on the next question."""
        if hasattr(self.llm, "_graph"):
            self.llm._graph = None

    def handle(self, text: str, session: Session) -> Reply:
        """Answer one message."""
        reply = self._handle(text, session)
        session.history = (session.history + [(text, reply.text)])[-20:]
        log.info("chat intent=%s pending=%s", reply.intent, session.pending)
        return reply

    def _handle(self, text: str, session: Session) -> Reply:
        intent = route(text)
        name = intent.name if intent else None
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
        return self._llm(text, session)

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

    def _llm(self, text: str, session: Session) -> Reply:
        self.registry.last_proposal = None
        try:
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
        return Reply(answer, "llm", prop.to_dict() if prop else None)
