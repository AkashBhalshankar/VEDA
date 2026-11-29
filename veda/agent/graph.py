"""LangGraph tool-calling agent on Ollama, used when the rule-based router does not match.

The agent sees the same tools as the router. Destructive tools only create proposals; approval happens
outside the LLM (the user says "yes, do it" or clicks Approve), so the model can never delete anything.
"""

from __future__ import annotations

import logging
from typing import Any

from veda.agent.registry import Registry

log = logging.getLogger("veda.agent")

SYSTEM_PROMPT = (
    "You are VEDA, a helpful assistant running on the user's Windows PC. "
    "Reply in one short line unless the user asks for detail. "
    "Use the tools for any fact about this PC; never invent numbers or paths. "
    "Cleanup and kill tools only create a proposal: tell the user to say 'yes, do it' to approve. "
    "Never claim that something was deleted or ended."
)


def _as_langchain_tools(registry: Registry) -> list:
    from langchain_core.tools import StructuredTool

    tools = []
    for tool in registry.tools.values():
        def run(_name: str = tool.name, **kwargs: Any) -> str:
            return registry.call(_name, kwargs).text

        tools.append(StructuredTool.from_function(func=run, name=tool.name, description=tool.description,
                                                  args_schema=tool.schema))
    return tools


def build_graph(cfg: dict, registry: Registry, model: Any = None):
    """Compile the agent graph: model -> (tool calls?) -> tools -> model ... -> answer."""
    from langchain_core.messages import SystemMessage
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition

    if model is None:
        from langchain_ollama import ChatOllama

        oc = cfg["ollama"]
        model = ChatOllama(model=oc["brain_model"], base_url=oc["host"], temperature=0, num_predict=256,
                           client_kwargs={"timeout": float(oc.get("timeout_sec", 180))})
    tools = _as_langchain_tools(registry)
    bound = model.bind_tools(tools)

    def call_model(state: MessagesState) -> dict:
        return {"messages": [bound.invoke([SystemMessage(SYSTEM_PROMPT), *state["messages"]])]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", call_model)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", tools_condition)
    graph.add_edge("tools", "model")
    return graph.compile()


class LlmAgent:
    """Lazily builds the graph on first use (keeps startup fast and RAM low)."""

    def __init__(self, cfg: dict, registry: Registry, model: Any = None, max_steps: int = 8):
        self.cfg, self.registry, self.model, self.max_steps = cfg, registry, model, max_steps
        self._graph = None

    def run(self, text: str) -> str:
        from langchain_core.messages import HumanMessage

        if self._graph is None:
            self._graph = build_graph(self.cfg, self.registry, self.model)
        result = self._graph.invoke({"messages": [HumanMessage(text)]}, {"recursion_limit": self.max_steps})
        content = result["messages"][-1].content
        if isinstance(content, list):  # some models return content blocks
            content = " ".join(str(c.get("text", c)) if isinstance(c, dict) else str(c) for c in content)
        return str(content).strip() or "Done."
