"""HUD data: live metrics (with cached temperatures), briefing, boot status checks and health history."""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from veda import db
from veda.tools import alerts, health

log = logging.getLogger("veda.hud")


def greeting(name: str, now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    part = "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 17 else "evening"  # 0-4 h: evening
    return f"Good {part}, {name}." if name else f"Good {part}."


class HudService:
    """Builds metrics/briefing/status. Injected functions keep it testable without real hardware."""

    def __init__(self, cfg: dict, snapshot: Callable[[], dict] = health.snapshot,
                 temps: Callable[[], dict] = health.temperatures, clock: Callable[[], float] = time.time):
        self.cfg, self.snapshot, self.read_temps, self.clock = cfg, snapshot, temps, clock
        self._temps: dict | None = None
        self._temps_at = -1e18
        self._history_at = -1e18
        self._lock = threading.Lock()
        db.init_db(cfg["paths"]["db_file"])  # history needs the schema even if nothing else created it yet

    def temperatures(self) -> dict:
        """Cached: reading temperatures on Windows spawns PowerShell, too slow for every 2 s tick."""
        now = self.clock()
        if now - self._temps_at >= float(self.cfg["hud"]["temp_interval_sec"]):
            self._temps_at = now
            try:
                self._temps = self.read_temps()
            except Exception as exc:  # sensors are optional
                log.info("temperature read failed: %s", exc)
                self._temps = {"available": False, "sensors": []}
        return self._temps or {"available": False, "sensors": []}

    def metrics(self) -> dict:
        """One live update for the rings and alerts."""
        with self._lock:
            snap = self.snapshot()
            temps = self.temperatures()
            score, reasons = alerts.health_score(snap, temps)
            found = alerts.make_alerts(snap, self.cfg["alerts"], temps)
            system = os.environ.get("SystemDrive", "C:").upper()
            disk = next((d for d in snap["disks"] if d["mount"].upper().startswith(system)),
                        max(snap["disks"], key=lambda d: d["percent"], default=None))
            data = {"type": "metrics", "ts": self.clock(), "cpu": snap["cpu_percent"], "ram": snap["ram"]["percent"],
                    "disk": disk["percent"] if disk else 0, "disk_mount": disk["mount"] if disk else "",
                    "disks": snap["disks"], "battery": snap.get("battery"), "uptime_sec": snap.get("uptime_sec", 0),
                    "temps": temps, "score": score, "score_reasons": reasons, "alerts": found}
            self._record(data)
            return data

    def _record(self, m: dict) -> None:
        if self.clock() - self._history_at < float(self.cfg["hud"]["history_sec"]):
            return
        self._history_at = self.clock()
        hot = max((s["celsius"] for s in m["temps"].get("sensors", [])), default=None)
        try:
            with closing(db.connect(self.cfg["paths"]["db_file"])) as conn, conn:
                conn.execute("INSERT INTO health_history(ts, cpu, ram, disk, temp, score) VALUES(?, ?, ?, ?, ?, ?)",
                             (datetime.now().isoformat(timespec="seconds"), m["cpu"], m["ram"], m["disk"], hot,
                              m["score"]))
        except Exception as exc:  # history is nice to have; never break live updates
            log.warning("could not store health history: %s", exc)

    def briefing(self, now: datetime | None = None) -> dict:
        """Morning-briefing card: what matters right now, in a few lines."""
        m = self.metrics()
        downloads = Path(self.cfg["junk"]["downloads_dir"])
        cutoff = self.clock() - 86400
        new_files = 0
        if downloads.is_dir():
            try:
                new_files = sum(1 for e in os.scandir(downloads)
                                if e.is_file(follow_symlinks=False) and e.stat().st_mtime >= cutoff)
            except OSError:
                pass
        hours = m["uptime_sec"] // 3600
        lines = [f"Health score {m['score']}/100" + (f" ({m['score_reasons'][0]})" if m["score_reasons"] else ""),
                 f"{len(m['alerts'])} alert{'s' if len(m['alerts']) != 1 else ''}" if m["alerts"] else "No alerts",
                 f"{new_files} new file{'s' if new_files != 1 else ''} in Downloads today",
                 f"Up {hours // 24} days {hours % 24} h" if hours >= 24 else f"Up {hours} h"]
        from veda.productivity.actions import Productivity

        try:
            mine = Productivity(self.cfg).summary()
            if mine["reminders_today"]:
                lines.append(f"{mine['reminders_today']} reminder{'s' if mine['reminders_today'] != 1 else ''} today")
            lines.extend(mine["prep"])
            if mine["todos_open"]:
                lines.append(f"{mine['todos_open']} open to-do{'s' if mine['todos_open'] != 1 else ''}")
        except Exception as exc:  # the briefing must still load without them
            log.info("briefing: reminders/to-dos unavailable: %s", exc)
        return {"greeting": greeting(self.cfg.get("user_name", ""), now), "score": m["score"],
                "alerts": len(m["alerts"]), "new_downloads": new_files, "lines": lines}

    def status(self, ollama_ok: Callable[[], bool] | None = None, mic: Callable[[], Any] | None = None,
               internet: Callable[[], bool] | None = None) -> dict:
        """Boot checks, fast (each check has a short timeout)."""
        from veda.doctor import check_mic, check_ollama, check_voice_models

        checks = [{"name": "Backend", "status": "ok", "detail": "online"}]
        if ollama_ok is None:
            res, _ = check_ollama(self.cfg)
            checks.append({"name": "Ollama", "status": res.status, "detail": res.detail})
        else:
            ok = ollama_ok()
            checks.append({"name": "Ollama", "status": "ok" if ok else "fail", "detail": "running" if ok else "down"})
        res = (mic or check_mic)()
        checks.append({"name": "Microphone", "status": res.status, "detail": res.detail})
        m = self.metrics()
        checks.append({"name": "Disk", "status": "warn" if any(a["id"].startswith("disk") for a in m["alerts"])
                       else "ok", "detail": f"{m['disk_mount']} {m['disk']:.0f}% used"})
        net = (internet or self.internet)()
        checks.append({"name": "Internet", "status": "ok" if net else "warn",
                       "detail": "online" if net else "offline (core features still work)"})
        voice = check_voice_models(self.cfg)
        checks.append({"name": "Voice", "status": voice.status, "detail": voice.detail})
        fails = [c for c in checks if c["status"] == "fail"]
        summary = "all systems online" if not fails else f"{len(fails)} system{'s' if len(fails) > 1 else ''} offline"
        name = self.cfg.get("user_name", "")
        spoken = greeting(name).rstrip(".") + f", {summary}."
        return {"checks": checks, "ok": not fails, "greeting": spoken}

    def internet(self) -> bool:
        """TCP connect to a well-known address (no data is sent)."""
        host, _, port = str(self.cfg["hud"]["internet_check"]).rpartition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=1.5):
                return True
        except (OSError, ValueError):
            return False
