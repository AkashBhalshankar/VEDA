# covers: F3, P1
"""Health and system tools (F3) with fake psutil, commands and registry."""

import json
from types import SimpleNamespace as NS

from veda.tools import health, system


class FakePs:
    def __init__(self, battery=True, temps=None):
        self._battery, self._temps = battery, temps

    def virtual_memory(self):
        return NS(total=16 * 2**30, available=4 * 2**30, percent=75.0)

    def disk_partitions(self, all=False):
        return [NS(mountpoint="C:\\", opts="rw,fixed"), NS(mountpoint="E:\\", opts="rw,removable")]

    def disk_usage(self, _mount):
        return NS(total=100, used=90, free=10, percent=90.0)

    def sensors_battery(self):
        return NS(percent=81.4, power_plugged=False, secsleft=3600) if self._battery else None

    def cpu_percent(self, interval=None):
        return 12.5

    def cpu_count(self):
        return 8

    def boot_time(self):
        return 0

    def sensors_temperatures(self):
        return self._temps or {}


def test_snapshot_reports_cpu_ram_disks_battery(monkeypatch):
    s = health.snapshot(FakePs(), cpu_interval=0)
    assert s["cpu_percent"] == 12.5 and s["cpu_count"] == 8
    assert s["ram"]["percent"] == 75.0 and s["ram"]["used"] == 12 * 2**30
    assert s["disks"][0]["mount"] == "C:\\"
    assert s["battery"] == {"percent": 81, "plugged": False, "secs_left": 3600}
    assert s["uptime_sec"] > 0
    assert health.snapshot(FakePs(battery=False), cpu_interval=0)["battery"] is None


def test_temperatures_from_psutil_wmi_or_unavailable():
    ps = FakePs(temps={"coretemp": [NS(label="Core 0", current=55.04)]})
    assert health.temperatures(ps, run=lambda a, t: None)["sensors"] == [{"name": "Core 0", "celsius": 55.0}]
    wmi = health.temperatures(FakePs(), run=lambda a, t: "3132\n")
    if wmi["available"]:  # WMI path only runs on Windows
        assert abs(wmi["sensors"][0]["celsius"] - 40.05) <= 0.051  # 3132 tenths of Kelvin = 40.05 C
    none = health.temperatures(FakePs(), run=lambda a, t: None)
    assert none["available"] is False and "unavailable" in none["note"]


def test_smart_via_smartctl():
    outputs = {"--scan": "/dev/sda -d nvme # first\n", "-H": "SMART overall-health self-assessment test result: PASSED"}
    res = health.smart_status(run=lambda a, t: outputs[a[1]], which=lambda n: "smartctl")
    assert res["disks"] == [{"name": "/dev/sda", "health": "PASSED", "source": "smartctl"}]


def test_smart_via_get_physicaldisk_or_unavailable():
    payload = json.dumps({"FriendlyName": "NVMe SSD", "MediaType": "SSD", "HealthStatus": "Healthy", "Size": 512})
    res = health.smart_status(run=lambda a, t: payload, which=lambda n: None)
    if res["available"]:
        assert res["disks"][0]["health"] == "Healthy"
    assert health.smart_status(run=lambda a, t: None, which=lambda n: None)["available"] is False


class FakeKey:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "HKCU", "HKLM"

    def OpenKey(self, hive, path):
        if hive == "HKCU" and path.endswith("Run"):
            return FakeKey([("Spotify", "spotify.exe --minimized", 1)])
        raise OSError("missing")

    def EnumValue(self, key, i):
        if i >= len(key.values):
            raise OSError("no more")
        return key.values[i]


def test_startup_apps_from_registry_and_folder(tmp_path):
    folder = tmp_path / "Microsoft/Windows/Start Menu/Programs/Startup"
    folder.mkdir(parents=True)
    (folder / "Discord.lnk").write_text("x")
    (folder / "desktop.ini").write_text("x")
    apps = health.startup_apps(env={"APPDATA": str(tmp_path)}, winreg=FakeWinreg())
    assert {"name": "Spotify", "command": "spotify.exe --minimized", "source": "HKCU Run"} in apps
    assert [a["name"] for a in apps if a["source"] == "Startup folder"] == ["Discord"]


def test_run_cmd_handles_missing_program_and_failures():
    assert health.run_cmd(["definitely-not-a-real-program-xyz"]) is None
    assert health.run_powershell("x", run=lambda a, t: "out") == "out"


class FakeProc:
    def __init__(self, pid, name, rss, cpu):
        self.info = {"pid": pid, "name": name, "memory_info": NS(rss=rss)}
        self._cpu = cpu

    def cpu_percent(self, _interval):
        return self._cpu


class FakeProcPs:
    def __init__(self):
        self.procs = [FakeProc(4, "System", 10**9, 1), FakeProc(10, "chrome.exe", 500, 5),
                      FakeProc(11, "chrome.exe", 900, 1), FakeProc(12, "code.exe", 700, 30)]

    def process_iter(self, _attrs):
        return iter(self.procs)


def test_top_processes_by_memory_and_cpu():
    by_mem = system.top_processes("memory", 2, ps=FakeProcPs())
    assert [p["pid"] for p in by_mem] == [11, 12]  # System (PID 4) is hidden
    by_cpu = system.top_processes("cpu", 1, ps=FakeProcPs(), sleep=lambda s: None)
    assert by_cpu[0]["name"] == "code.exe" and by_cpu[0]["cpu"] == 30


def test_find_processes_by_name_pid_and_partial():
    ps = FakeProcPs()
    assert [p["pid"] for p in system.find_processes("chrome", ps=ps)] == [11, 10]
    assert [p["pid"] for p in system.find_processes("CODE.EXE", ps=ps)] == [12]
    assert [p["pid"] for p in system.find_processes("12", ps=ps)] == [12]
    assert [p["name"] for p in system.find_processes("chr", ps=ps)] == ["chrome.exe", "chrome.exe"]
    assert system.find_processes("nothing", ps=ps) == []
