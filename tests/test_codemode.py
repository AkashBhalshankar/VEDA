"""Code Mode: the model writes a few lines of Python against the tool API; a locked-down interpreter runs it."""

from __future__ import annotations

import time

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from veda.agent import codemode
from veda.agent.codemode import CodeError, api_text, check, execute, extract_code, signature
from veda.agent.graph import LlmAgent
from veda.agent.registry import Registry, ToolResult

NAMES = {"find_junk", "disk_usage", "print", "len", "str", "range", "sorted"}


@pytest.fixture
def reg(cfg, safety):
    return Registry(cfg, safety, junk_env={})


# ---- the sandbox refuses anything that is not plain data wrangling ----------------------------------------------


@pytest.mark.parametrize("code,why", [
    ("import os", "Import"),
    ("from os import system", "ImportFrom"),
    ("def f():\n    pass", "FunctionDef"),
    ("class A: pass", "ClassDef"),
    ("while True:\n    pass", "While"),
    ("x = lambda: 1", "Lambda"),
    ("with open('x') as f:\n    pass", "With"),
    ("try:\n    pass\nexcept Exception:\n    pass", "Try"),
    ("global x", "Global"),
    ("(x := 5)", "NamedExpr"),
    ("x = [].__class__", "attribute .__class__"),
    ("print('{0.__class__}'.format(1))", "attribute .format"),
    ("print(''.format_map({}))", "attribute .format_map"),
    ("x = str._private", "attribute ._private"),
    ("__import__('os')", "__import__() is not available"),
    ("x = __builtins__", "names starting with __"),
    ("eval('1')", "eval() is not available"),
    ("exec('1')", "exec() is not available"),
    ("open('secrets.txt')", "open() is not available"),
    ("getattr(str, 'join')", "getattr() is not available"),
    ("kill_process('x')", "kill_process() is not available"),  # only the listed functions exist
    ("x = (", "syntax error"),
    ("del x", "Delete"),
    ("await x", "Await"),
])
def test_check_refuses_dangerous_or_unlisted_code(code, why):
    with pytest.raises(CodeError, match=why.replace("(", r"\(").replace(")", r"\)").replace(".", r"\.")):
        check(code, NAMES)


def test_check_accepts_ordinary_wrangling():
    check("a = disk_usage()\nb = find_junk()\nfor line in a.splitlines()[:3]:\n    print(line.upper() + b.strip())\n"
          "x = [len(s) for s in sorted(['b', 'a']) if s]\nprint(f'{x[0]} items', 3 + 4 * 2)", NAMES)


# ---- execution ------------------------------------------------------------------------------------------------


def test_execute_runs_tools_and_collects_prints(reg):
    out = execute("a = find_junk()\nprint('Junk check: ' + a)\nprint(len(a) > 0)", reg, ["find_junk", "disk_usage"])
    assert out.startswith("Junk check: ") and out.endswith("True")
    assert execute("find_junk()", reg, ["find_junk"]) == reg.call("find_junk").text  # nothing printed: last tool text
    with pytest.raises(CodeError, match="printed nothing"):
        execute("x = 1 + 1", reg, ["find_junk"])


def test_chr_is_available_for_newlines_as_the_prompt_example_uses_it(reg):
    assert execute("print('a' + chr(10) + 'b')", reg, ["find_junk"]) == "a" + chr(10) + "b"


def test_positional_arguments_map_to_tool_parameters(reg):
    out = execute("print(add_note('buy milk'))\nprint(find_notes('milk'))", reg, ["add_note", "find_notes"])
    assert "buy milk" in out and out.count("milk") >= 2


def test_runtime_errors_calls_and_time_are_capped(reg):
    with pytest.raises(CodeError, match="ZeroDivisionError"):
        execute("print(1 / 0)", reg, ["find_junk"])
    with pytest.raises(CodeError, match="too many tool calls"):
        execute("for i in range(20):\n    find_junk()", reg, ["find_junk"])
    with pytest.raises(CodeError, match="range is too long"):
        execute("for i in range(10 ** 7):\n    pass", reg, ["find_junk"])
    with pytest.raises(CodeError, match="NameError"):
        execute("print(os)", reg, ["find_junk"])  # no module is reachable
    reg.tools["find_junk"].func = lambda: time.sleep(1) or ToolResult("x")
    with pytest.raises(CodeError, match="ran too long"):
        execute("find_junk()", reg, ["find_junk"], timeout=0.2)


def test_the_code_can_only_make_proposals_never_apply_them(reg, safety):
    execute("print(clean_junk())", reg, ["clean_junk"])
    assert reg.last_proposal is None or reg.last_proposal.status == "proposed"  # nothing was moved or deleted


# ---- prompt pieces ----------------------------------------------------------------------------------------------


def test_signatures_and_code_extraction(reg):
    assert signature(reg.tools["disk_usage"]).startswith("def disk_usage(path: str = None) -> str:  # What is using")
    assert signature(reg.tools["add_note"]).startswith("def add_note(text: str) -> str:")
    text = api_text(reg, ["find_junk", "nope", "set_reminder"])
    assert text.count("\n") == 1 and "def set_reminder(text: str)" in text
    assert extract_code("Sure!\n```python\nprint(1)\n```\nbye") == "print(1)"
    assert extract_code("```\nprint(2)\n```") == "print(2)"
    assert extract_code("print(disk_usage())") == "print(disk_usage())"  # a bare snippet is accepted
    assert extract_code("I cannot do that.") == "" and extract_code("") == ""


# ---- the retry loop and the agent -------------------------------------------------------------------------------


def test_answer_retries_once_with_the_error(cfg, reg):
    prompts = []

    def ask(system, user):
        prompts.append(user)
        return "```python\nprint(1 / 0)\n```" if len(prompts) == 1 else "```python\nprint('fixed ' + find_junk())\n```"

    out = codemode.answer(cfg, reg, "any junk?", ["find_junk"], "", ask)
    assert out.startswith("fixed ") and "failed: ZeroDivisionError" in prompts[1]
    with pytest.raises(CodeError, match="no ```python block"):
        codemode.answer(cfg, reg, "x", ["find_junk"], "", lambda s, u: "I refuse")
    assert "Functions:" in codemode.SYSTEM and "set_reminder('remind me in 10 minutes" in codemode.SYSTEM


class Scripted(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def test_agent_uses_code_mode_when_enabled_and_falls_back_when_it_fails(cfg, reg):
    cfg["agent"]["code_mode"] = True
    good = Scripted(messages=iter([AIMessage(content="```python\nprint('Junk: ' + find_junk())\n```")]))
    assert LlmAgent(cfg, reg, model=good).run("is there anything I can tidy up?").startswith("Junk: ")
    bad = Scripted(messages=iter([AIMessage(content="no code here"), AIMessage(content="still none"),
                                  AIMessage(content="", tool_calls=[{"name": "find_junk", "args": {}, "id": "c"}]),
                                  AIMessage(content="No junk found, via tool calls.")]))
    assert LlmAgent(cfg, reg, model=bad).run("is there anything I can tidy up?") == "No junk found, via tool calls."
    cfg["agent"]["code_mode"] = False  # off: ordinary tool calling, the code is never asked for
    plain = Scripted(messages=iter([AIMessage(content="", tool_calls=[{"name": "find_junk", "args": {}, "id": "c"}]),
                                    AIMessage(content="Plain tool answer.")]))
    assert LlmAgent(cfg, reg, model=plain).run("is there anything I can tidy up?") == "Plain tool answer."
    assert LlmAgent(cfg, reg, model=Scripted(messages=iter([AIMessage(content="Hi!")]))).run("hello there") == "Hi!"
    assert cfg["agent"]["code_timeout_sec"] == 120


def test_compound_requests_skip_the_rules_only_in_code_mode(cfg, safety):
    from veda.agent.assistant import Assistant, Session
    from veda.agent.router import is_compound

    for text, expected in [
        ("show me what is using memory and check if there is junk I could clean", True),
        ("remind me in 10 minutes to stretch and also add stretch to my to-do list", True),
        ("how much did I spend this week and what is my study streak", True),
        ("add milk and eggs to my todo list", False), ("what is eating my disk", False),
        ("remind me to call mom and dad tomorrow at 5", False), ("check disk", False),
    ]:
        assert is_compound(text) is expected, text

    class Llm:
        def run(self, text, history=None):
            return "llm did both"

    reg = Registry(cfg, safety, junk_env={})
    a = Assistant(cfg, safety, reg, llm=Llm())
    text = "show me what is using memory and check if there is junk I could clean"
    assert a.handle(text, Session()).intent == "find_junk"  # code mode off: the first matching rule answers
    cfg["agent"]["code_mode"] = True
    assert a.handle(text, Session()).text == "llm did both"  # on: the model handles both parts
    assert a.handle("what is eating my disk", Session()).intent == "disk_usage"  # single requests stay instant
