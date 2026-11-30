"""Start VEDA when you log in to Windows: a tiny launcher in your Startup folder (easy to see, easy to remove)."""

from __future__ import annotations

import os
from pathlib import Path

LAUNCHER = "VEDA (autostart).vbs"
DELAY_MS = 15000  # let Windows, the network, audio and Ollama settle before VEDA starts


def startup_dir(env: dict | None = None) -> Path:
    appdata = (os.environ if env is None else env).get("APPDATA")
    if not appdata:
        raise OSError("APPDATA is not set; autostart only works on Windows")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def project_launcher(root: Path) -> Path:
    return root / "scripts" / "VEDA.vbs"


def launcher_text(project_vbs: Path, delay_ms: int = DELAY_MS) -> str:
    """VBScript: wait a little, then run the project's VEDA.vbs (window style 0: no console flash)."""
    return ('\' Starts VEDA when you log in. Remove it with: python -m veda autostart off  (or delete this file)\r\n'
            f'WScript.Sleep {int(delay_ms)}\r\n'
            f'CreateObject("WScript.Shell").Run "wscript.exe ""{project_vbs}""", 0, False\r\n')


def enable(root: Path, folder: Path | None = None, delay_ms: int = DELAY_MS) -> Path:
    target = project_launcher(root)
    if not target.is_file():
        raise FileNotFoundError(f"launcher not found: {target}")
    folder = folder or startup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LAUNCHER
    path.write_text(launcher_text(target, delay_ms), encoding="utf-8")
    return path


def disable(folder: Path | None = None) -> bool:
    path = (folder or startup_dir()) / LAUNCHER
    if path.is_file():
        path.unlink()
        return True
    return False


def status(folder: Path | None = None) -> tuple[bool, Path]:
    path = (folder or startup_dir()) / LAUNCHER
    return path.is_file(), path
