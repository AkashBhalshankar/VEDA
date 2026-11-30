# covers: F4, P1
"""Doctor checks (F4) using fakes for Ollama, disk and microphone."""

import json

from tests.conftest import FakeOllama, FakeSoundDevice, fake_usage
from veda import doctor
from veda.doctor import FAIL, OK, WARN


def by_name(results):
    return {r.name: r for r in results}


def test_all_good_reports_ready(cfg, ollama, mic):
    results = doctor.run_doctor(cfg, http=ollama, mic_module=mic, usage=fake_usage(100))
    r = by_name(results)
    assert r["ollama"].status == OK
    assert r["brain model"].status == OK
    assert r["router model"].status == OK
    assert r["llm reply"].status == OK and "OK" in r["llm reply"].detail
    assert r["database"].status == OK
    assert r["logging"].status == OK
    assert r["microphone"].status == OK and "Laptop Mic" in r["microphone"].detail
    assert any(n.startswith("disk") for n in r)
    assert not doctor.has_failures(results)
    assert "All systems ready." in doctor.format_report(results)


def test_generate_request_uses_brain_model_and_timeout(cfg, ollama, mic):
    doctor.run_doctor(cfg, http=ollama, mic_module=mic, usage=fake_usage(100))
    url, payload, timeout = ollama.calls[-1]
    assert url.endswith("/api/generate")
    assert payload["model"] == "qwen2.5:7b" and payload["stream"] is False
    assert timeout == cfg["ollama"]["timeout_sec"]


def test_ollama_down_fails_models_and_llm(cfg, mic):
    results = by_name(doctor.run_doctor(cfg, http=FakeOllama(down=True), mic_module=mic, usage=fake_usage(100)))
    assert results["ollama"].status == FAIL and "ollama serve" in results["ollama"].detail
    assert results["models"].status == FAIL
    assert results["llm reply"].status == FAIL


def test_missing_brain_model_fails_with_pull_hint(cfg, mic):
    fake = FakeOllama(models=["qwen2.5:3b"])
    results = by_name(doctor.run_doctor(cfg, http=fake, mic_module=mic, usage=fake_usage(100)))
    assert results["brain model"].status == FAIL
    assert "ollama pull qwen2.5:7b" in results["brain model"].detail
    assert results["llm reply"].status == FAIL
    assert not any(c[0].endswith("/api/generate") for c in fake.calls)


def test_missing_router_model_is_only_a_warning(cfg):
    results = by_name(doctor.check_models(cfg, ["qwen2.5:7b"]))
    assert results["brain model"].status == OK
    assert results["router model"].status == WARN


def test_bare_model_name_matches_latest_tag(cfg):
    cfg["ollama"]["brain_model"] = "nomic-embed-text"
    cfg["ollama"]["router_model"] = None
    cfg["rag"]["embed_model"] = None
    results = doctor.check_models(cfg, ["nomic-embed-text:latest"])
    assert [r.status for r in results] == [OK]


def test_llm_timeout_and_empty_reply_fail(cfg):
    assert doctor.check_llm(cfg, http=FakeOllama(gen_error=True)).status == FAIL
    assert doctor.check_llm(cfg, http=FakeOllama(reply="  ")).status == FAIL


def test_skip_llm_does_not_call_generate(cfg, ollama, mic):
    results = by_name(doctor.run_doctor(cfg, skip_llm=True, http=ollama, mic_module=mic, usage=fake_usage(100)))
    assert results["llm reply"].status == WARN
    assert not any(c[0].endswith("/api/generate") for c in ollama.calls)


def test_disk_thresholds(cfg):
    assert {r.status for r in doctor.check_disk(cfg, fake_usage(50))} == {OK}
    assert {r.status for r in doctor.check_disk(cfg, fake_usage(5))} == {WARN}
    assert {r.status for r in doctor.check_disk(cfg, fake_usage(1))} == {FAIL}


def test_disk_reports_free_space_and_handles_errors(cfg):
    result = doctor.check_disk(cfg, fake_usage(42, total_gb=200))[0]
    assert "42.0 GB free of 200 GB" in result.detail

    def broken(_path):
        raise OSError("drive gone")

    assert {r.status for r in doctor.check_disk(cfg, broken)} == {WARN}


def test_mic_none_found_and_errors_are_warnings():
    no_input = FakeSoundDevice([{"name": "Speakers", "max_input_channels": 0}])
    assert doctor.check_mic(no_input).status == WARN
    broken = FakeSoundDevice([], error=RuntimeError("PortAudio not initialized"))
    assert doctor.check_mic(broken).status == WARN


def test_mic_uses_default_input_device():
    sd = FakeSoundDevice([{"name": "Speakers", "max_input_channels": 0},
                          {"name": "Array Mic", "max_input_channels": 1},
                          {"name": "USB Mic", "max_input_channels": 1}], default_input=2)
    result = doctor.check_mic(sd)
    assert result.status == OK and "USB Mic" in result.detail and "2 input devices" in result.detail


def test_mic_missing_library_is_unknown(monkeypatch):
    def fail_import(_name):
        raise ImportError("No module named sounddevice")

    monkeypatch.setattr(doctor.importlib, "import_module", fail_import)
    result = doctor.check_mic()
    assert result.status == WARN and "unknown" in result.detail


def test_config_warns_when_defaults_used(cfg):
    assert doctor.check_config(cfg).status == OK
    cfg["config_found"] = False
    assert doctor.check_config(cfg).status == WARN


def test_database_failure_is_reported(cfg, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a folder", encoding="utf-8")
    cfg["paths"]["db_file"] = blocker / "veda.db"
    assert doctor.check_database(cfg).status == FAIL


def test_json_report_shape(cfg, mic):
    results = doctor.run_doctor(cfg, http=FakeOllama(down=True), mic_module=mic, usage=fake_usage(100))
    data = json.loads(doctor.to_json(results))
    assert data["ok"] is False
    assert {"name", "status", "detail", "data"} <= set(data["checks"][0])
    assert "failed" in doctor.format_report(results)
