"""PC health: CPU, RAM, disks, battery, uptime, temperatures, SMART and startup apps (all read-only)."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import psutil

log = logging.getLogger("veda.health")

RunFn = Callable[[list[str], float], str | None]


def run_cmd(args: list[str], timeout: float = 20.0) -> str | None:
    """Run a command without a window; return stdout, or None on any failure."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("command failed %s: %s", args[0], exc)
        return None
    return proc.stdout if proc.returncode == 0 else None


def run_powershell(script: str, timeout: float = 20.0, run: RunFn = run_cmd) -> str | None:
    return run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)


def snapshot(ps: Any = psutil, cpu_interval: float = 0.5) -> dict:
    """CPU, RAM, fixed disks, battery and uptime."""
    mem = ps.virtual_memory()
    disks = []
    for part in ps.disk_partitions(all=False):
        if os.name == "nt" and "fixed" not in part.opts.lower():
            continue
        try:
            u = ps.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append({"mount": part.mountpoint, "total": u.total, "used": u.used, "free": u.free,
                      "percent": u.percent})
    battery = None
    sensors_battery = getattr(ps, "sensors_battery", None)
    bat = sensors_battery() if sensors_battery else None
    if bat is not None:
        secs = bat.secsleft if isinstance(bat.secsleft, int) and bat.secsleft >= 0 else None
        battery = {"percent": round(bat.percent), "plugged": bool(bat.power_plugged), "secs_left": secs}
    return {
        "cpu_percent": ps.cpu_percent(interval=cpu_interval),
        "cpu_count": ps.cpu_count(),
        "ram": {"total": mem.total, "used": mem.total - mem.available, "percent": mem.percent},
        "disks": disks,
        "battery": battery,
        "uptime_sec": int(time.time() - ps.boot_time()),
    }


def temperatures(ps: Any = psutil, run: RunFn = run_cmd) -> dict:
    """Temperatures in Celsius where the hardware exposes them (often needs admin on Windows)."""
    sensors = []
    reader = getattr(ps, "sensors_temperatures", None)
    if reader:
        for name, entries in (reader() or {}).items():
            sensors += [{"name": e.label or name, "celsius": round(e.current, 1)} for e in entries]
    if not sensors and os.name == "nt":
        out = run_powershell("Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
                             "| Select-Object -ExpandProperty CurrentTemperature", run=run)
        for i, line in enumerate((out or "").split()):
            if line.strip().isdigit():
                sensors.append({"name": f"thermal zone {i}", "celsius": round(int(line) / 10 - 273.15, 1)})
    if not sensors:
        return {"available": False, "sensors": [], "note": "unavailable (try running as administrator)"}
    return {"available": True, "sensors": sensors}


def smart_status(run: RunFn = run_cmd, which: Callable[[str], str | None] = shutil.which) -> dict:
    """Disk health via smartctl if installed, else Windows' Get-PhysicalDisk health status."""
    disks = []
    if which("smartctl"):
        scan = run(["smartctl", "--scan"], 20) or ""
        for line in scan.splitlines():
            dev = line.split(" ", 1)[0]
            if not dev:
                continue
            out = run(["smartctl", "-H", dev], 30) or ""
            match = re.search(r"(?:result|Status):\s*(\S+)", out)
            disks.append({"name": dev, "health": match.group(1) if match else "unknown", "source": "smartctl"})
    elif os.name == "nt":
        out = run_powershell("Get-PhysicalDisk | Select-Object FriendlyName,MediaType,HealthStatus,Size "
                             "| ConvertTo-Json", run=run)
        try:
            data = json.loads(out) if out else []
        except json.JSONDecodeError:
            data = []
        for d in data if isinstance(data, list) else [data]:
            disks.append({"name": d.get("FriendlyName"), "health": str(d.get("HealthStatus", "unknown")),
                          "media": d.get("MediaType"), "size": d.get("Size"), "source": "Get-PhysicalDisk"})
    if not disks:
        return {"available": False, "disks": [], "note": "unavailable (install smartmontools for full SMART)"}
    return {"available": True, "disks": disks}


def _registry_entries(winreg: Any) -> list[dict]:
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "HKCU Run"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\RunOnce", "HKCU RunOnce"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", "HKLM Run"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "HKLM Run (32-bit)"),
    ]
    apps = []
    for hive, path, source in keys:
        try:
            with winreg.OpenKey(hive, path) as key:
                i = 0
                while True:
                    try:
                        name, value, _type = winreg.EnumValue(key, i)
                    except OSError:
                        break
                    apps.append({"name": name, "command": str(value), "source": source})
                    i += 1
        except OSError:
            continue
    return apps


def startup_apps(env: Mapping[str, str] | None = None, winreg: Any = None) -> list[dict]:
    """Programs that start with Windows (registry Run keys and Startup folders)."""
    env = os.environ if env is None else env
    apps = []
    if winreg is None and os.name == "nt":
        import winreg as _winreg

        winreg = _winreg
    if winreg is not None:
        apps += _registry_entries(winreg)
    folders = []
    if env.get("APPDATA"):
        folders.append((Path(env["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup", "Startup folder"))
    if env.get("ProgramData"):
        folders.append((Path(env["ProgramData"]) / "Microsoft/Windows/Start Menu/Programs/StartUp",
                        "Startup folder (all users)"))
    for folder, source in folders:
        if folder.is_dir():
            for item in sorted(folder.iterdir()):
                if item.name.lower() != "desktop.ini":
                    apps.append({"name": item.stem, "command": str(item), "source": source})
    return apps
