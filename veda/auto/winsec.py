"""Windows security checks: Defender status and quick scan, pending Windows updates (PowerShell, read-only)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime

from veda.tools.health import run_powershell

Run = Callable[..., str | None]

STATUS_PS = ("Get-MpComputerStatus | Select-Object AntivirusEnabled,RealTimeProtectionEnabled,"
             "AntivirusSignatureLastUpdated,QuickScanEndTime,FullScanEndTime,AMServiceEnabled | ConvertTo-Json")
SCAN_PS = "Start-MpScan -ScanType QuickScan; (Get-MpThreatDetection | Measure-Object).Count"
UPDATES_PS = ("$s = New-Object -ComObject Microsoft.Update.Session; "
              "$r = $s.CreateUpdateSearcher().Search('IsInstalled=0 and IsHidden=0'); "
              "$r.Updates | ForEach-Object { $_.Title }")


def _when(value) -> datetime | None:
    """PowerShell JSON dates look like '/Date(1700000000000)/' or ISO text."""
    if value is None:
        return None
    text = str(value)
    if m := re.search(r"Date\((-?\d+)", text):
        return datetime.fromtimestamp(int(m.group(1)) / 1000)
    try:
        return datetime.fromisoformat(text.replace("Z", ""))
    except ValueError:
        return None


def defender_status(run: Run = run_powershell, now: datetime | None = None) -> tuple[str, dict]:
    out = run(STATUS_PS, timeout=25)
    if not out:
        return ("I couldn't read Windows Defender's status (it may be replaced by another antivirus, or PowerShell "
                "is blocked)."), {}
    try:
        d = json.loads(out)
    except ValueError:
        return "Defender gave an answer I couldn't read.", {}
    now = now or datetime.now()
    sig, scan = _when(d.get("AntivirusSignatureLastUpdated")), _when(d.get("QuickScanEndTime"))
    full = _when(d.get("FullScanEndTime"))
    problems = []
    if not d.get("AntivirusEnabled"):
        problems.append("antivirus is OFF")
    if not d.get("RealTimeProtectionEnabled"):
        problems.append("real-time protection is OFF")
    if sig and (now - sig).days >= 3:
        problems.append(f"virus definitions are {(now - sig).days} days old")
    last_scan = max([x for x in (scan, full) if x], default=None)
    parts = [f"Defender: antivirus {'on' if d.get('AntivirusEnabled') else 'OFF'}, real-time protection "
             f"{'on' if d.get('RealTimeProtectionEnabled') else 'OFF'}"]
    if sig:
        parts.append(f"definitions updated {sig:%d %b}")
    parts.append(f"last scan {last_scan:%d %b}" if last_scan else "no scan recorded")
    text = ", ".join(parts) + "."
    if problems:
        text += " Needs attention: " + "; ".join(problems) + ". Open Windows Security to fix it."
    elif not last_scan or (now - last_scan).days > 14:
        text += " It's been a while since a scan. Say 'run a defender scan'."
    else:
        text += " All good."
    return text, {**d, "problems": problems}


def quick_scan(run: Run = run_powershell) -> tuple[bool, str]:
    out = run(SCAN_PS, timeout=1800)
    if out is None:
        return False, "The Defender scan could not run (it may need administrator rights or another antivirus is active)."  # noqa: E501
    m = re.search(r"(\d+)\s*$", out.strip())
    found = int(m.group(1)) if m else 0
    return True, ("Defender quick scan finished." + (f" It has {found} threat detection(s) on record: open Windows "
                  "Security to review them." if found else " No threats recorded."))


def pending_updates(run: Run = run_powershell) -> tuple[str, list[str]]:
    out = run(UPDATES_PS, timeout=180)
    if out is None:
        return "I couldn't check Windows Update (it may be busy, or PowerShell is blocked).", []
    titles = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if not titles:
        return "Windows is up to date: no pending updates.", []
    head = "; ".join(t[:70] for t in titles[:3])
    more = f" and {len(titles) - 3} more" if len(titles) > 3 else ""
    return f"{len(titles)} Windows update{'s' if len(titles) != 1 else ''} waiting: {head}{more}.", titles
