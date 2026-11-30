"""Explain an error: instant rule-based hints for common ones, and (optionally) the local model for the rest."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

PIP_NAMES = {"cv2": "opencv-python", "PIL": "pillow", "yaml": "pyyaml", "sklearn": "scikit-learn",
             "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "dateutil": "python-dateutil", "jwt": "pyjwt",
             "docx": "python-docx", "fitz": "pymupdf", "serial": "pyserial", "Crypto": "pycryptodome"}


def last_error_block(text: str, lines: int = 25) -> str:
    """The tail of a log that contains the error: from the last 'Traceback' (or the last 25 lines)."""
    text = (text or "").strip()
    at = text.rfind("Traceback (most recent call last)")
    block = text[at:] if at >= 0 else "\n".join(text.splitlines()[-lines:])
    return block[-4000:]


def hints(text: str) -> list[tuple[str, str]]:
    """[(what happened, what to do)] for the errors we recognize, most specific first."""
    out: list[tuple[str, str]] = []

    def add(what: str, fix: str) -> None:
        out.append((what, fix))

    if m := re.search(r"No module named '([\w.]+)'", text):
        top = m.group(1).split(".")[0]
        add(f"Python can't find the module '{top}'.", f"Install it in the project's environment: pip install "
            f"{PIP_NAMES.get(top, top)}  (and check you're using the project's .venv).")
    if m := re.search(r"ImportError: cannot import name '(\w+)' from '([\w.]+)'", text):
        add(f"'{m.group(2)}' has no '{m.group(1)}'.", "The package version may differ from what the code expects "
            "(upgrade or pin it), or the name is misspelled or moved.")
    if m := re.search(r'File "([^"]+)", line (\d+)\n.*\n.*\n?(SyntaxError|IndentationError|TabError): (.*)', text):
        add(f"{m.group(3)} in {m.group(1)} line {m.group(2)}: {m.group(4)}.",
            "Look at that line and the one before it: a missing bracket, quote, colon or wrong indentation.")
    elif m := re.search(r"(SyntaxError|IndentationError|TabError): (.+)", text):
        add(f"{m.group(1)}: {m.group(2)}.", "Check for a missing bracket, quote or colon, or mixed tabs and spaces.")
    if m := re.search(r"(FileNotFoundError|NotADirectoryError)[^\n]*['\"]([^'\"]+)['\"]", text):
        add(f"The file or folder '{m.group(2)}' doesn't exist.", "Check the path and the working directory you ran "
            "from (relative paths depend on it).")
    if m := re.search(r"PermissionError[^\n]*['\"]([^'\"]+)['\"]", text):
        add(f"Windows won't let this program use '{m.group(1)}'.", "It may be open in another program, read-only, or "
            "in a protected folder. Close it or run from a folder you own.")
    if m := re.search(r"KeyError: ([^\n]+)", text):
        add(f"The dictionary has no key {m.group(1)}.", "Print the keys, or use .get() with a default.")
    if m := re.search(r"AttributeError: ('?[\w.]+'? object has no attribute '\w+'|"
                      r"module '[\w.]+' has no attribute '\w+')", text):
        add(f"AttributeError: {m.group(1)}.", "The object isn't what you expect (often None, or a different type): "
            "print its type just before the failing line.")
    if m := re.search(r"TypeError: ([^\n]+)", text):
        add(f"TypeError: {m.group(1)}", "Check the argument types and counts of the call on the failing line.")
    if m := re.search(r"(ValueError|IndexError|ZeroDivisionError|RecursionError|UnicodeDecodeError): ([^\n]+)", text):
        add(f"{m.group(1)}: {m.group(2)}", "Check the values reaching the failing line.")
    if re.search(r"UnicodeEncodeError|charmap", text):
        add("Windows' console can't print some characters.", "Set PYTHONIOENCODING=utf-8 or open files with "
            "encoding='utf-8'.")
    if m := re.search(r"(?:Address already in use|EADDRINUSE|WinError 10048)[^\n]*?(\d{3,5})?", text):
        port = re.search(r"(?:port\s*|:)(\d{4,5})\b", text)
        which = f" (port {port.group(1)})" if port else ""
        add("The port is already taken by another program.",
            f"Stop the other copy{which} or choose a different port. 'netstat -ano' shows who has it.")
    if re.search(r"Cannot find module|MODULE_NOT_FOUND|npm ERR! missing", text):
        add("Node can't find a package.", "Run npm install in the project folder.")
    if m := re.search(r"npm ERR! (?:code )?(E\w+)", text):
        add(f"npm failed ({m.group(1)}).", "Read the lines just above for the real reason; deleting node_modules and "
            "running npm install again fixes many of these.")
    if re.search(r"is not recognized as an internal or external command|command not found", text):
        add("That command isn't installed or isn't on PATH.", "Install the tool or open a new terminal after "
            "installing it (PATH changes need a new terminal).")
    if re.search(r"CONFLICT \(", text):
        add("Git found a merge conflict.", "Open the listed files, choose the right lines between the <<<<<<< and "
            ">>>>>>> markers, then git add and commit.")
    if re.search(r"fatal: not a git repository", text):
        add("This folder isn't a git repository.", "Run git init, or cd into the project folder.")
    if re.search(r"Permission denied \(publickey\)|Authentication failed|could not read Username", text):
        add("Git couldn't log in to the remote.", "Check your GitHub login or token (git credential manager) and "
            "that the remote URL is yours.")
    if m := re.findall(r"^FAILED (\S+)(?: - (.*))?$", text, re.M):
        add(f"{len(m)} test(s) failed, first: {m[0][0]}" + (f" ({m[0][1]})" if m[0][1] else "") + ".",
            "Run that one test alone (pytest <test id> -x) and read its assertion output.")
    return out


def format_hints(found: list[tuple[str, str]], limit: int = 3) -> str:
    if not found:
        return ""
    return "\n".join(f"- {what}\n  Fix: {fix}" for what, fix in found[:limit])


def ask_model(cfg: dict, text: str, post=None) -> str | None:
    """A short explanation from the local model (None if Ollama is unreachable)."""
    host = cfg["ollama"]["host"].rstrip("/")
    body = {"model": cfg["ollama"]["brain_model"], "stream": False, "options": {"num_predict": 220, "temperature": 0.2},
            "messages": [
                {"role": "system", "content": "You are a senior developer helping on a Windows PC. Explain the error "
                 "below in at most 4 short sentences: the cause, then the most likely fix as one concrete step."},
                {"role": "user", "content": text[-3500:]}]}
    try:
        if post is not None:
            data = post(f"{host}/api/chat", body)
        else:
            req = urllib.request.Request(f"{host}/api/chat", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=float(cfg["ollama"].get("timeout_sec", 180))) as resp:  # noqa: S310
                data = json.loads(resp.read())
        return (data.get("message") or {}).get("content", "").strip() or None
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None
