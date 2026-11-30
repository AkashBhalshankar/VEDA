"""Shared fixtures: an isolated config in a temp dir and fakes for Ollama, disk and mic."""

import itertools
import logging
import os
import shutil
import time
import urllib.error
from pathlib import Path

import pytest

from veda.config import load_config
from veda.safety import PathGuard, RecycleBin, Safety
from veda.safety.recycle import build_info_record


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Never read the real veda.yaml or env overrides during tests."""
    monkeypatch.delenv("VEDA_CONFIG", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setenv("VEDA_NO_DOTENV", "1")
    for secret in ("VEDA_TELEGRAM_TOKEN", "BRAVE_API_KEY"):
        monkeypatch.delenv(secret, raising=False)
    monkeypatch.chdir(tmp_path)
    yield
    logger = logging.getLogger("veda")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture
def cfg(tmp_path):
    """Config pointing every path into tmp_path."""
    file = tmp_path / "veda.yaml"
    file.write_text("paths:\n  data_dir: data\n  log_dir: logs\n", encoding="utf-8")
    loaded = load_config(file)
    voice = loaded["voice"]  # placeholder model files so "all systems ready" scenarios stay ready
    for rel in [voice["stt"]["model"], *voice["stt"]["models"].values(), voice["translate_model"],
                *voice["voices"].values()]:
        target = voice["models_dir"] / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    return loaded


class FakeOllama:
    """Stands in for http_json: records calls and returns canned replies."""

    def __init__(self, models=("qwen2.5:7b", "qwen2.5:3b", "nomic-embed-text:latest"), reply="OK", down=False,
                 gen_error=False):
        self.models, self.reply, self.down, self.gen_error = list(models), reply, down, gen_error
        self.calls = []

    def __call__(self, url, payload=None, timeout=10.0):
        self.calls.append((url, payload, timeout))
        if self.down:
            raise urllib.error.URLError("connection refused")
        if url.endswith("/api/tags"):
            return {"models": [{"name": m} for m in self.models]}
        if url.endswith("/api/generate"):
            if self.gen_error:
                raise TimeoutError("timed out")
            return {"response": self.reply}
        raise AssertionError(f"unexpected url {url}")


class FakeSoundDevice:
    """Minimal sounddevice stand-in."""

    class _Default:
        def __init__(self, device):
            self.device = device

    def __init__(self, devices, default_input=0, error=None):
        self._devices, self.default, self._error = devices, self._Default((default_input, 0)), error

    def query_devices(self):
        if self._error:
            raise self._error
        return self._devices


def fake_usage(free_gb, total_gb=500):
    """disk_usage replacement returning a fixed free size."""
    gb = 1024**3

    def usage(_path):
        return (total_gb * gb, (total_gb - free_gb) * gb, free_gb * gb)

    return usage


class FakeBin(RecycleBin):
    """Recycle Bin in a temp folder that writes real-format $I/$R records, so restore code runs for real."""

    def __init__(self, bin_root, fixed=True, permanent=False):
        bin_root.mkdir(parents=True, exist_ok=True)
        self.permanent = permanent
        self.counter = itertools.count(1)
        super().__init__(bin_root=bin_root, trash_fn=self._trash, fixed_drive=lambda _p: fixed)

    def _trash(self, path):
        src = Path(path)
        if self.permanent:  # simulate a bin bypass (file deleted, no record)
            src.unlink()
            return
        ident = f"{next(self.counter):06d}{src.suffix}"
        size = src.stat().st_size
        shutil.move(str(src), str(self.bin_root / f"$R{ident}"))
        (self.bin_root / f"$I{ident}").write_bytes(build_info_record(str(src), size, time.time()))


class FakeProcesses:
    """Process table stand-in for kill tests."""

    def __init__(self, procs):
        self.procs = {p["pid"]: dict(p) for p in procs}
        self.terminated = []

    def info(self, pid):
        return dict(self.procs[pid]) if pid in self.procs else None

    def terminate(self, pid):
        self.terminated.append(pid)
        self.procs.pop(pid)


@pytest.fixture
def fake_bin(tmp_path):
    return FakeBin(tmp_path / "bin")


@pytest.fixture
def home(tmp_path):
    """Fake user profile with Downloads and a temp folder."""
    h = tmp_path / "home"
    for sub in ("Downloads", "Documents", "AppData/Local/Temp", "AppData/Roaming/Microsoft"):
        (h / sub).mkdir(parents=True)
    return h


@pytest.fixture
def safety(cfg, fake_bin, home):
    guard = PathGuard(cfg, env={}, home=home)
    return Safety(cfg, recycle=fake_bin, guard=guard,
                  processes=FakeProcesses([{"pid": 1234, "name": "notepad.exe", "create_time": 1.0},
                                           {"pid": 999, "name": "svchost.exe", "create_time": 1.0}]))


def make_file(path, size=10, age_days=0):
    """Create a file of `size` bytes, optionally back-dated."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if age_days:
        old = time.time() - age_days * 86400
        os.utime(path, (old, old))
    return path


@pytest.fixture
def ollama():
    return FakeOllama()


@pytest.fixture
def mic():
    return FakeSoundDevice([{"name": "Laptop Mic", "max_input_channels": 2},
                            {"name": "Speakers", "max_input_channels": 0}])
