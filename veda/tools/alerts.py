"""Health score (0-100) and proactive alerts from a health snapshot. Pure functions: easy to test."""

from __future__ import annotations

from collections.abc import Mapping


def _hottest(temps: Mapping | None) -> float | None:
    if not temps or not temps.get("available"):
        return None
    values = [s["celsius"] for s in temps.get("sensors", [])]
    return max(values) if values else None


def health_score(snap: Mapping, temps: Mapping | None = None) -> tuple[int, list[str]]:
    """Score from 100 down, with the reasons that lowered it."""
    score, reasons = 100, []

    def lose(points: int, why: str) -> None:
        nonlocal score
        score -= points
        reasons.append(why)

    cpu, ram = snap.get("cpu_percent", 0), snap.get("ram", {}).get("percent", 0)
    if cpu > 90:
        lose(15, f"CPU busy ({cpu:.0f}%)")
    elif cpu > 75:
        lose(5, f"CPU high ({cpu:.0f}%)")
    if ram > 90:
        lose(20, f"memory nearly full ({ram:.0f}%)")
    elif ram > 80:
        lose(8, f"memory high ({ram:.0f}%)")
    for d in snap.get("disks", []):
        if d["percent"] > 95:
            lose(25, f"{d['mount']} almost full ({d['percent']:.0f}%)")
        elif d["percent"] > 85:
            lose(10, f"{d['mount']} filling up ({d['percent']:.0f}%)")
    hot = _hottest(temps)
    if hot is not None and hot > 90:
        lose(20, f"very hot ({hot:.0f}C)")
    elif hot is not None and hot > 80:
        lose(8, f"warm ({hot:.0f}C)")
    bat = snap.get("battery")
    if bat and not bat.get("plugged") and bat.get("percent", 100) < 15:
        lose(10, f"battery low ({bat['percent']}%)")
    return max(0, min(100, score)), reasons


def make_alerts(snap: Mapping, limits: Mapping, temps: Mapping | None = None) -> list[dict]:
    """Alerts with action buttons. An action is a chat command, so cleanup still goes through dry run + approval."""
    alerts = []
    for d in snap.get("disks", []):
        if d["percent"] > float(limits["disk_percent"]):
            mount = d["mount"].rstrip("\\")
            alerts.append({
                "id": f"disk-{mount.rstrip(':').lower()}", "level": "high" if d["percent"] > 95 else "warn",
                "title": f"{mount} is {d['percent']:.0f}% full",
                "detail": f"{d['free'] / 1024**3:.1f} GB free",
                "actions": [{"label": "Clean junk", "command": "clean junk"},
                            {"label": "Review first", "command": f"what's eating my disk {mount}"}],
            })
    ram = snap.get("ram", {}).get("percent", 0)
    if ram > float(limits["ram_percent"]):
        alerts.append({"id": "ram", "level": "warn", "title": f"Memory at {ram:.0f}%",
                       "detail": "Some apps are using a lot of RAM",
                       "actions": [{"label": "Show top apps", "command": "top processes"}]})
    cpu = snap.get("cpu_percent", 0)
    if cpu > float(limits["cpu_percent"]):
        alerts.append({"id": "cpu", "level": "warn", "title": f"CPU at {cpu:.0f}%", "detail": "The PC is busy",
                       "actions": [{"label": "Show busy apps", "command": "top processes by cpu"}]})
    hot = _hottest(temps)
    if hot is not None and hot > float(limits["temp_c"]):
        alerts.append({"id": "temp", "level": "high", "title": f"Running hot ({hot:.0f}C)",
                       "detail": "Check vents and heavy apps",
                       "actions": [{"label": "Show busy apps", "command": "top processes by cpu"}]})
    bat = snap.get("battery")
    if bat and not bat.get("plugged") and bat.get("percent", 100) < float(limits["battery_percent"]):
        alerts.append({"id": "battery", "level": "warn", "title": f"Battery at {bat['percent']}%",
                       "detail": "Plug in soon", "actions": []})
    return alerts


def alert_commands(alerts: list[dict]) -> set[str]:
    """All commands the current alerts offer (used to validate alert button requests)."""
    return {a["command"] for alert in alerts for a in alert["actions"]}
