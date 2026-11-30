"""LangGraph tool-calling agent on Ollama, used when the rule-based router does not match.

The agent sees the same tools as the router. Destructive tools only create proposals; approval happens
outside the LLM (the user says "yes, do it" or clicks Approve), so the model can never delete anything.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from veda.agent.registry import Registry
from veda.agent.stream import SentenceSplitter, whole_sentences
from veda.persona import chat_prompt, system_prompt, temperature

log = logging.getLogger("veda.agent")


# What the user says -> the tools worth offering the model. Only these go into the prompt: each tool description costs
# prompt tokens, and on a CPU 50 tools (3,500 tokens) took minutes before the model read the question.
HINTS: list[tuple[str, list[str]]] = [
    (r"junk|tidy|clean|clear|temp|cache|trash|declutter|free up", ["find_junk", "clean_junk", "disk_usage"]),
    (r"disk|drive|storage|full|space|gigabyte|\bgb\b", ["disk_usage", "largest_files", "find_junk"]),
    (r"big|large|huge|biggest|heavy", ["largest_files", "top_processes"]),
    (r"duplicate|copies|twice|same file", ["find_duplicates"]),
    (r"old|unused|ancient|untouched", ["find_old_files"]),
    (r"slow|lag|hang|freez|sluggish|speed|fast|performance", ["top_processes", "system_health", "startup_apps"]),
    (r"hot|temperature|heat|fan|overheat|warm", ["temperatures", "system_health"]),
    (r"battery|ram|memory|cpu|health|status|uptime|power", ["system_health", "top_processes"]),
    (r"process|program|app|running|kill|close|stop|end ", ["top_processes", "kill_process"]),
    (r"startup|boot|start up", ["startup_apps"]),
    (r"smart|ssd|hdd|hard drive", ["disk_health"]),
    (r"find|where|locate|document|file|folder|pdf|invoice|photo|picture|resume|notes? about", ["search_files"]),
    (r"remind|alarm|timer|wake me|alert me", ["set_reminder", "list_reminders", "cancel_reminder"]),
    (r"note|jot|write down|remember", ["add_note", "find_notes"]),
    (r"to-?do|task|chore", ["add_todo", "list_todos", "finish_todo"]),
    (r"prepar|syllabus|revis|study (plan|next|status|progress|log)|\btopics?\b|my prep", ["prep_status", "prep_log",
                                                                                           "prep_next"]),
    (r"spen[dt]|expense|paid|budget|money|rupee|bought", ["add_expense", "expense_summary"]),
    (r"journal|diary", ["add_journal", "read_journal"]),
    (r"convert|calculat|percent|plus|minus|times|divided|how many .* in", ["convert_units", "calculate"]),
    (r"clipboard|copied|paste", ["clipboard_history"]),
    (r"screen|ocr", ["read_screen"]),
    (r"web|google|internet|online|news|latest|research|startup idea", ["web_search", "read_page", "research"]),
    (r"focus|pomodoro", ["focus_timer"]),
]


def select_tools(text: str, registry: Registry, limit: int = 8) -> list[str]:
    """Names of the tools worth offering for this message (empty = plain conversation, no tools at all)."""
    low = (text or "").lower()
    chosen: list[str] = []
    for pattern, names in HINTS:
        if re.search(pattern, low):
            chosen += [n for n in names if n not in chosen]
    words = set(re.findall(r"[a-z]{4,}", low))
    for tool in registry.tools.values():  # plugin tools and anything else: match on the tool's own name
        if tool.llm and tool.name not in chosen and words & set(tool.name.split("_")):
            chosen.append(tool.name)
    return [n for n in chosen if n in registry.tools and registry.tools[n].llm][:limit]


def _as_langchain_tools(registry: Registry, only: list[str] | None = None) -> list:
    from langchain_core.tools import StructuredTool

    tools = []
    for tool in registry.tools.values():
        if not tool.llm or (only is not None and tool.name not in only):
            continue
        def run(_name: str = tool.name, **kwargs: Any) -> str:
            return registry.call(_name, kwargs).text

        tools.append(StructuredTool.from_function(func=run, name=tool.name, description=tool.description,
                                                  args_schema=tool.schema))
    return tools


def build_graph(cfg: dict, registry: Registry, model: Any = None, only: list[str] | None = None):
    """Compile the agent graph: model -> (tool calls?) -> tools -> model ... -> answer."""
    from langchain_core.messages import SystemMessage
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition

    if model is None:
        from langchain_ollama import ChatOllama

        oc = cfg["ollama"]
        model = ChatOllama(model=oc["brain_model"], base_url=oc["host"], temperature=0, num_predict=256,
                           keep_alive=oc.get("keep_alive", "30m"), num_thread=oc.get("num_thread") or None,
                           client_kwargs={"timeout": float(oc.get("timeout_sec", 180))})
    tools = _as_langchain_tools(registry, only)
    bound = model.bind_tools(tools)

    prompt = system_prompt(cfg)

    def call_model(state: MessagesState) -> dict:
        return {"messages": [bound.invoke([SystemMessage(prompt), *state["messages"]])]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", call_model)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", tools_condition)
    graph.add_edge("tools", "model")
    return graph.compile()


class LlmAgent:
    """Answers what the rule router could not. Plain conversation goes to a small fast model with no tools; anything
    that sounds like a PC task gets only the few relevant tools (see `select_tools`)."""

    def __init__(self, cfg: dict, registry: Registry, model: Any = None, max_steps: int = 8):
        self.cfg, self.registry, self.model, self.max_steps = cfg, registry, model, max_steps
        self._graph = None  # kept for callers that reset the agent after a model or style change
        self._chat: Any = None
        self.cancel: Callable[[], bool] | None = None  # set by the voice pipeline: True once you interrupt

    def reset(self) -> None:
        self._graph = self._chat = None

    def _chat_model(self) -> Any:
        if self.model is not None:  # tests inject a fake
            return self.model
        if self._chat is None:
            from langchain_ollama import ChatOllama

            oc = self.cfg["ollama"]
            self._chat = ChatOllama(model=oc.get("chat_model") or oc["router_model"], base_url=oc["host"],
                                    temperature=temperature(self.cfg), num_predict=int(oc.get("chat_tokens", 120)),
                                    keep_alive=oc.get("keep_alive", "30m"), num_thread=oc.get("num_thread") or None,
                                    client_kwargs={"timeout": float(oc.get("timeout_sec", 180))})
        return self._chat

    def _ask_code(self, system: str, user: str) -> str:
        """One non-streaming question to the brain model for code (temperature 0, no tools bound)."""
        from langchain_core.messages import HumanMessage, SystemMessage

        if self.model is not None:
            return self._text(self.model.invoke([SystemMessage(system), HumanMessage(user)]).content)
        from langchain_ollama import ChatOllama

        oc = self.cfg["ollama"]
        model = ChatOllama(model=oc["brain_model"], base_url=oc["host"], temperature=0, num_predict=350,
                           keep_alive=oc.get("keep_alive", "30m"), num_thread=oc.get("num_thread") or None,
                           client_kwargs={"timeout": float(oc.get("timeout_sec", 180))})
        return self._text(model.invoke([SystemMessage(system), HumanMessage(user)]).content)

    @staticmethod
    def _raw(content: Any) -> str:
        if isinstance(content, list):
            return "".join(str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content)
        return str(content or "")

    @staticmethod
    def _text(content: Any) -> str:
        if isinstance(content, list):  # some models return content blocks
            content = " ".join(str(c.get("text", c)) if isinstance(c, dict) else str(c) for c in content)
        return str(content).strip()

    def is_chat(self, text: str) -> bool:
        """True when `text` is plain conversation (no tools): the reply can stream sentence by sentence."""
        return not select_tools(text, self.registry)

    def _stream_chat(self, messages: list, on_sentence: Callable[[str], None]) -> str:
        """Ask the chat model and hand over each finished sentence while the rest is still being written."""
        from langchain_core.messages import SystemMessage

        splitter, spoken = SentenceSplitter(), []
        for chunk in self._chat_model().stream([SystemMessage(chat_prompt(self.cfg)), *messages]):
            if self.cancel is not None and self.cancel():  # you interrupted: stop writing
                return " ".join(spoken)
            for sentence in splitter.feed(self._raw(chunk.content)):  # keep the spaces between streamed words
                spoken.append(sentence)
                on_sentence(sentence)
        tail = splitter.flush()
        if tail:
            spoken.append(tail)
            on_sentence(tail)
        return " ".join(spoken)

    def run(self, text: str, history: list[tuple[str, str]] | None = None,
            on_sentence: Callable[[str], None] | None = None) -> str:
        """Answer `text`; `history` (recent user/assistant pairs) lets follow-ups like "and the D drive?" work.

        With `on_sentence`, a plain conversation reply is delivered sentence by sentence as it is written.
        """
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        messages = []
        for user, reply in (history or [])[-3:]:
            messages += [HumanMessage(user), AIMessage(reply[:500])]
        messages.append(HumanMessage(text))
        names = select_tools(text, self.registry)
        if not names:  # conversation: no tool descriptions in the prompt, a small model, a short reply
            if on_sentence is not None:
                return self._stream_chat(messages, on_sentence) or "Hmm, I lost my words for a second. Say that again?"
            out = self._chat_model().invoke([SystemMessage(chat_prompt(self.cfg)), *messages])
            return whole_sentences(self._text(out.content)) or "Hmm, I lost my words for a second. Say that again?"
        log.info("llm tools offered: %s", ", ".join(names))
        if self.cfg.get("agent", {}).get("code_mode"):
            try:
                from veda.agent import codemode

                recent = chr(10).join(f"User: {u}{chr(10)}VEDA: {r[:300]}" for u, r in (history or [])[-3:])
                return codemode.answer(self.cfg, self.registry, text, names, recent, self._ask_code)
            except codemode.CodeError as exc:  # the model's code never worked: fall back to ordinary tool calls
                log.info("code mode gave up (%s); using tool calls", exc)
        graph = build_graph(self.cfg, self.registry, self.model, only=names)
        result = graph.invoke({"messages": messages}, {"recursion_limit": self.max_steps})
        return self._text(result["messages"][-1].content) or "Done."


def warm_models(cfg: dict, post=None) -> list[str]:
    """Load the chat and brain models into memory in the background, so the first question is not a cold start."""
    import json
    import urllib.request

    oc = cfg["ollama"]
    done = []
    for model in dict.fromkeys([oc.get("chat_model") or oc["router_model"], oc["brain_model"]]):
        body = {"model": model, "prompt": "", "stream": False, "keep_alive": oc.get("keep_alive", "30m")}
        try:
            if post is not None:
                post(f"{oc['host'].rstrip('/')}/api/generate", body)
            else:
                req = urllib.request.Request(f"{oc['host'].rstrip('/')}/api/generate", json.dumps(body).encode(),
                                             {"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=300).read()  # noqa: S310
            done.append(model)
        except Exception as exc:  # Ollama not running yet: the first question will load it instead
            log.info("could not pre-load %s: %s", model, type(exc).__name__)
    return done
