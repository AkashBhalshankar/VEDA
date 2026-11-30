"""Code Mode: instead of calling tools one at a time (one slow model round trip each), the model writes a few lines
of Python against a small typed API of VEDA's tools, and VEDA runs that code in a locked-down interpreter.

Why: on a CPU every model round trip costs seconds, and several steps ("find big files, then check free space")
become one generation. The idea comes from Cloudflare's "Code Mode" for MCP.

Safety: the code can only call the offered tool functions (which still only create proposals for anything risky),
plus a few harmless builtins. It is checked before it runs: no imports, no attribute names starting with an
underscore, no `.format`, no while loops, no function or class definitions, and a cap on tool calls and run time.
"""

from __future__ import annotations

import ast
import logging
import re
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger("veda.codemode")

ALLOWED = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.Name, ast.Load, ast.Store, ast.Constant, ast.Call,
    ast.keyword, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.If, ast.For, ast.JoinedStr,
    ast.FormattedValue, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice, ast.ListComp,
    ast.GeneratorExp, ast.comprehension, ast.IfExp, ast.Attribute, ast.Pass, ast.Break, ast.Continue,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not, ast.And,
    ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)
BLOCKED_ATTRS = {"format", "format_map", "mro"}
MAX_CALLS = 12


class CodeError(Exception):
    """The generated code was refused or failed; the message says why (it is shown to the model on a retry)."""


def check(code: str, allowed_names: set[str]) -> ast.Module:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise CodeError(f"syntax error: {exc.msg} (line {exc.lineno})") from exc
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED):
            raise CodeError(f"{type(node).__name__} is not allowed here")
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr in BLOCKED_ATTRS):
            raise CodeError(f"the attribute .{node.attr} is not allowed")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise CodeError("names starting with __ are not allowed")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in allowed_names:
            raise CodeError(f"{node.func.id}() is not available; use only the listed functions")
    return tree


def _range(*args: int) -> range:
    r = range(*args)
    if len(r) > 1000:
        raise CodeError("range is too long")
    return r


SAFE_BUILTINS: dict[str, Any] = {
    "len": len, "chr": chr, "sum": sum, "min": min,
    "max": max, "sorted": sorted, "range": _range, "enumerate": enumerate,
    "zip": zip, "str": str, "int": int, "float": float, "round": round, "abs": abs, "list": list, "dict": dict,
    "set": set, "tuple": tuple, "bool": bool, "any": any, "all": all, "reversed": reversed,
    "True": True, "False": False, "None": None,
}


def signature(tool: Any) -> str:
    """One compact Python stub per tool: what the model sees instead of a JSON schema."""
    args = []
    for name, (typ, default, _help) in tool.params.items():
        t = getattr(typ, "__name__", "str")
        args.append(f"{name}: {t}" if default is ... else f"{name}: {t} = None")
    first = re.split(r"(?<=[.!?])\s", tool.description.strip())[0][:110]
    return f"def {tool.name}({', '.join(args)}) -> str:  # {first}"


def api_text(registry: Any, names: list[str]) -> str:
    return "\n".join(signature(registry.tools[n]) for n in names if n in registry.tools)


SYSTEM = (
    "You answer by writing Python 3 code. Use ONLY the functions listed below; each returns text. Rules: no imports, "
    "no def/class, no while loops, no open/eval/exec. Put your whole answer in one ```python block. Pick the "
    "functions that match the question (memory or cpu use -> top_processes or system_health; junk -> find_junk; "
    "disk space -> disk_usage; biggest files -> largest_files). Prefer read-only functions: call clean_* or kill_* "
    "only if the user asked to clean or kill something. Functions that take a text parameter must get the user's own "
    "words, including times and amounts, for example set_reminder('remind me in 10 minutes to stretch'). Each "
    "function returns a few lines; print() them (joined with a space or newline) so the key facts and numbers are "
    "in the answer. Call print() once at the end. Example for 'check memory and junk':" + chr(10) +
    "```python" + chr(10) + "mem = top_processes('memory')" + chr(10) + "junk = find_junk()" + chr(10) +
    "print(mem + chr(10) + junk)" + chr(10) + "```" + chr(10) +
    "Functions:" + chr(10) + "{api}")


def extract_code(reply: str) -> str:
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", reply or "", re.S)
    if m:
        return m.group(1).strip()
    return (reply or "").strip() if "print(" in (reply or "") else ""


def execute(code: str, registry: Any, names: list[str], timeout: float = 120.0) -> str:
    """Run checked code; returns what it printed (or the last tool text if it printed nothing)."""
    out: list[str] = []
    seen: list[str] = []
    calls = {"n": 0}
    env: dict[str, Any] = {}
    for name in names:
        def make(tool_name: str) -> Callable[..., str]:
            def call(*args: Any, **kwargs: Any) -> str:
                calls["n"] += 1
                if calls["n"] > MAX_CALLS:
                    raise CodeError("too many tool calls")
                tool = registry.tools[tool_name]
                if args:
                    kwargs = {**dict(zip(tool.params, args, strict=False)), **kwargs}
                text = registry.call(tool_name, kwargs).text
                seen.append(text)
                return text

            return call

        env[name] = make(name)
    env["print"] = lambda *a, **k: out.append(" ".join(str(x) for x in a))
    tree = check(code, set(env) | set(SAFE_BUILTINS) | {"print"})
    compiled = compile(tree, "<code-mode>", "exec")
    box: dict[str, BaseException] = {}

    def run() -> None:
        try:
            exec(compiled, {"__builtins__": SAFE_BUILTINS, **env})  # noqa: S102 - AST-checked, no builtins but the safe set
        except BaseException as exc:  # noqa: BLE001 - reported back to the model, never raised into VEDA
            box["err"] = exc

    thread = threading.Thread(target=run, name="veda-codemode", daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise CodeError("the code ran too long")
    if "err" in box:
        raise CodeError(f"{type(box['err']).__name__}: {str(box['err'])[:120]}")
    text = "\n".join(out).strip() or (seen[-1] if seen else "")
    if not text:
        raise CodeError("the code printed nothing")
    return text


def answer(cfg: dict, registry: Any, text: str, names: list[str], history_text: str, ask: Callable[[str, str], str],
           retries: int = 1) -> str:
    """Ask the model for code, run it, and retry once with the error. Raises CodeError if it never works."""
    system = SYSTEM.format(api=api_text(registry, names))
    prompt = (history_text + "\nUser: " + text).strip()
    error = ""
    for _ in range(retries + 1):
        reply = ask(system, prompt + (f"\n\nYour previous code failed: {error}. Fix it and answer again." if error
                                       else ""))
        code = extract_code(reply)
        if not code:
            error = "there was no ```python block"
            continue
        try:
            return execute(code, registry, names, float(cfg.get("agent", {}).get("code_timeout_sec", 120)))
        except CodeError as exc:
            log.info("code mode attempt failed: %s", exc)
            error = str(exc)
    raise CodeError(error)
