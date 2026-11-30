"""Run a project's test command (a short list of known tools, no shell) and summarize the result."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ALLOWED = {"python", "python3", "py", "pytest", "npm", "npx", "node", "pnpm", "yarn", "mvn", "gradle", "gradlew",
           "cargo", "go", "dotnet", "make", "uv", "ruff"}
MAX_OUTPUT = 20000


@dataclass
class RunResult:
    code: int | None
    output: str
    seconds: float
    timed_out: bool = False
    missing: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


def program_name(cmd0: str) -> str:
    return Path(cmd0).name.lower().rsplit(".", 1)[0] if "." in Path(cmd0).name else Path(cmd0).name.lower()


def allowed(cmd: list[str]) -> bool:
    return bool(cmd) and program_name(cmd[0]) in ALLOWED  # no shell is used, so arguments cannot chain commands


def run_command(cmd: list[str], cwd: Path, timeout: float = 600) -> RunResult:
    """Run `cmd` in `cwd` without a shell. The output is merged and cut to its last ~20,000 characters."""
    if not allowed(cmd):
        return RunResult(None, "", 0.0, missing=f"'{cmd[0] if cmd else ''}' is not on the list of programs I run")
    exe = shutil.which(cmd[0]) or (cmd[0] if os.path.isfile(cmd[0]) else None)
    if exe is None:
        return RunResult(None, "", 0.0, missing=f"{cmd[0]} was not found on this PC")
    start = time.monotonic()
    try:
        done = subprocess.run([exe, *cmd[1:]], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8", "CI": "1", "NO_COLOR": "1"})
        out = (done.stdout or "") + (("\n" + done.stderr) if done.stderr else "")
        return RunResult(done.returncode, out[-MAX_OUTPUT:], time.monotonic() - start)
    except subprocess.TimeoutExpired as exc:
        out = ((exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else exc.stdout or "")
        return RunResult(None, out[-MAX_OUTPUT:], time.monotonic() - start, timed_out=True)
    except OSError as exc:
        return RunResult(None, "", time.monotonic() - start, missing=str(exc))


def summarize_tests(output: str, code: int | None) -> str:
    """'120 passed, 1 failed in 3.2 s' from pytest / vitest / jest / maven / cargo / go output."""
    text = output[-6000:]
    pytest_line = (r"^[= ]*((?:\d+ (?:failed|passed|errors?|skipped|deselected|warnings?|xfailed|xpassed)(?:, )?)+"
                   r"|no tests ran) in ([\d.]+)s")
    if m := re.findall(pytest_line, text, re.M):  # with or without the "====" borders (pytest -q drops them)
        counts, secs = m[-1]
        return f"{counts.strip(' ,')} in {float(secs):.1f} s"
    if m := re.search(r"Tests\s+(?:(\d+) failed \| )?(\d+) passed", text):
        failed = f"{m.group(1)} failed, " if m.group(1) else ""
        return f"{failed}{m.group(2)} passed"
    if m := re.search(r"Tests:\s+(?:(\d+) failed, )?(?:(\d+) passed, )?(\d+) total", text):
        return f"{m.group(1) + ' failed, ' if m.group(1) else ''}{m.group(2) or 0} passed of {m.group(3)}"
    if m := re.findall(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", text):
        run, fails, errs = m[-1]
        return f"{run} run, {fails} failed, {errs} errors"
    if m := re.findall(r"test result: (\w+)\. (\d+) passed; (\d+) failed", text):
        return f"{m[-1][1]} passed, {m[-1][2]} failed"
    if re.search(r"^ok\s", text, re.M) or re.search(r"^FAIL\s", text, re.M):
        return f"{len(re.findall(r'^ok', text, re.M))} packages ok, {len(re.findall(r'^FAIL', text, re.M))} failed"
    return "passed" if code == 0 else f"exit code {code}"


def failing_tests(output: str, limit: int = 5) -> list[str]:
    names = re.findall(r"^FAILED (\S+)", output, re.M) or re.findall(r"^\s*(?:FAIL|✗|×)\s+(\S.*)$", output, re.M)
    return names[:limit]
