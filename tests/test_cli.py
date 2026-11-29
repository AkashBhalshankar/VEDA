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
