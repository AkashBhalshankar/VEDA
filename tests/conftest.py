"""Shared fixtures: an isolated config in a temp dir and fakes for Ollama, disk and mic."""

import logging
import urllib.error

import pytest

from veda.config import load_config


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Never read the real veda.yaml or env overrides during tests."""
    monkeypatch.delenv("VEDA_CONFIG", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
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
    return load_config(file)


class FakeOllama:
    """Stands in for http_json: records calls and returns canned replies."""

    def __init__(self, models=("qwen2.5:7b", "qwen2.5:3b"), reply="OK", down=False, gen_error=False):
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


@pytest.fixture
def ollama():
    return FakeOllama()


@pytest.fixture
def mic():
    return FakeSoundDevice([{"name": "Laptop Mic", "max_input_channels": 2},
                            {"name": "Speakers", "max_input_channels": 0}])
