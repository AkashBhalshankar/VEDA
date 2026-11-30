# covers: F4, F1, P1
"""Journey for P1: run `veda doctor` from the command line and read the result."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import FakeOllama, FakeSoundDevice, fake_usage
from veda import doctor, main

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def fakes(monkeypatch):
    """Patch run_doctor's external dependencies; return a setter for the Ollama fake."""
    state = {"ollama": FakeOllama()}
    mic = FakeSoundDevice([{"name": "Laptop Mic", "max_input_channels": 1}])
    real = doctor.run_doctor

    def patched(cfg, skip_llm=False, **_kw):
        return real(cfg, skip_llm=skip_llm, http=state["ollama"], mic_module=mic, usage=fake_usage(100))

    monkeypatch.setattr(main, "run_doctor", patched)
    return state


def test_doctor_ok_exit_zero(cfg, fakes, capsys):
    code = main.main(["--config", str(cfg["config_file"]), "doctor"])
    out = capsys.readouterr().out
    assert code == 0
    for word in ("ollama", "brain model", "disk", "microphone", "database"):
        assert word in out
    assert "All systems ready." in out


def test_doctor_json_and_failure_exit_one(cfg, fakes, capsys):
    fakes["ollama"] = FakeOllama(down=True)
    code = main.main(["--config", str(cfg["config_file"]), "doctor", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert data["ok"] is False


def test_skip_llm_flag(cfg, fakes, capsys):
    main.main(["--config", str(cfg["config_file"]), "doctor", "--skip-llm"])
    assert "skipped (--skip-llm)" in capsys.readouterr().out


def test_bad_config_exits_one(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("x: [\n", encoding="utf-8")
    assert main.main(["--config", str(bad), "doctor"]) == 1
    assert "[FAIL] config" in capsys.readouterr().out


def test_command_is_required(capsys):
    with pytest.raises(SystemExit):
        main.main([])


def test_python_dash_m_entrypoint_runs(tmp_path):
    proc = subprocess.run([sys.executable, "-m", "veda", "--version"], cwd=REPO,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0
    assert "veda" in proc.stdout


def test_autostart_writes_removes_and_reports(tmp_path):
    from veda import autostart, main

    root = tmp_path / "VEDA"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "VEDA.vbs").write_text("x")
    folder, out = tmp_path / "Startup", []
    assert main.run_autostart("status", root, folder, out.append) == 0 and "off" in out[-1]
    assert main.run_autostart("on", root, folder, out.append) == 0 and "15 seconds" in out[-1]
    text = (folder / autostart.LAUNCHER).read_text(encoding="utf-8")
    assert "WScript.Sleep 15000" in text and str(root / "scripts" / "VEDA.vbs") in text and ", 0, False" in text
    assert main.run_autostart("on", root, folder, out.append) == 0  # turning it on twice is harmless
    assert main.run_autostart("status", root, folder, out.append) == 0 and "ON" in out[-1]
    assert main.run_autostart("off", root, folder, out.append) == 0 and "turned off" in out[-1]
    assert main.run_autostart("off", root, folder, out.append) == 0 and "was not on" in out[-1]
    assert main.run_autostart("on", tmp_path / "nowhere", folder, out.append) == 1 and "FAIL" in out[-1]


def test_autostart_folder_comes_from_appdata_and_is_required(tmp_path):
    from veda import autostart

    assert autostart.startup_dir({"APPDATA": str(tmp_path)}) == (
        tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup")
    with pytest.raises(OSError, match="APPDATA"):
        autostart.startup_dir({})
