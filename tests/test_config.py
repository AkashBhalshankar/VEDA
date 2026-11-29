# covers: F1, P1
"""Configuration loading (F1)."""

from pathlib import Path

import pytest

from veda.config import DEFAULTS, ConfigError, deep_merge, expand_path, load_config


def test_defaults_used_when_no_file(tmp_path):
    cfg = load_config()
    assert cfg["config_found"] is False
    assert cfg["config_file"] is None
    assert cfg["ollama"]["brain_model"] == DEFAULTS["ollama"]["brain_model"]
    assert cfg["paths"]["data_dir"] == (tmp_path / "data").resolve()


def test_file_values_deep_merge_over_defaults(tmp_path):
    file = tmp_path / "veda.yaml"
    file.write_text("ollama:\n  brain_model: other:1b\ndisk:\n  min_free_gb: 3\n", encoding="utf-8")
    cfg = load_config(file)
    assert cfg["config_found"] is True
    assert cfg["ollama"]["brain_model"] == "other:1b"
    assert cfg["ollama"]["host"] == DEFAULTS["ollama"]["host"]  # untouched default kept
    assert cfg["disk"]["min_free_gb"] == 3
    assert cfg["disk"]["critical_free_gb"] == DEFAULTS["disk"]["critical_free_gb"]


def test_env_var_selects_config_file(tmp_path, monkeypatch):
    sub = tmp_path / "elsewhere"
    sub.mkdir()
    (sub / "custom.yaml").write_text("user_name: Tester\npaths:\n  data_dir: store\n", encoding="utf-8")
    monkeypatch.setenv("VEDA_CONFIG", str(sub / "custom.yaml"))
    cfg = load_config()
    assert cfg["user_name"] == "Tester"
    assert cfg["paths"]["data_dir"] == (sub / "store").resolve()  # relative to the config file's folder


def test_db_file_resolves_inside_data_dir(cfg, tmp_path):
    assert cfg["paths"]["db_file"] == (tmp_path / "data" / "veda.db").resolve()


def test_env_vars_and_home_are_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("VEDA_TEST_ROOT", str(tmp_path / "root"))
    file = tmp_path / "veda.yaml"
    file.write_text("paths:\n  log_dir: $VEDA_TEST_ROOT/logs\nprotected_paths: ['~/keep']\n", encoding="utf-8")
    cfg = load_config(file)
    assert cfg["paths"]["log_dir"] == (tmp_path / "root" / "logs").resolve()
    assert cfg["protected_paths"] == [(Path.home() / "keep").resolve()]


def test_ollama_host_env_override(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9999")
    cfg = load_config(tmp_path / "veda.yaml")
    assert cfg["ollama"]["host"] == "http://127.0.0.1:9999"


def test_empty_file_gives_defaults(tmp_path):
    file = tmp_path / "veda.yaml"
    file.write_text("", encoding="utf-8")
    assert load_config(file)["reply_style"] == "brief"


def test_invalid_yaml_raises_config_error(tmp_path):
    file = tmp_path / "veda.yaml"
    file.write_text("paths: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid YAML"):
        load_config(file)


def test_non_mapping_top_level_raises(tmp_path):
    file = tmp_path / "veda.yaml"
    file.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(file)


def test_section_with_wrong_type_raises(tmp_path):
    file = tmp_path / "veda.yaml"
    file.write_text("ollama: nope\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="'ollama'"):
        load_config(file)


def test_missing_explicit_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "missing.yaml")


def test_deep_merge_does_not_mutate_inputs():
    base = {"a": {"b": 1, "c": 2}}
    merged = deep_merge(base, {"a": {"b": 5}})
    assert merged == {"a": {"b": 5, "c": 2}}
    assert base == {"a": {"b": 1, "c": 2}}


def test_expand_path_keeps_absolute(tmp_path):
    assert expand_path(tmp_path / "x", Path("unused")) == (tmp_path / "x").resolve()


def test_repo_veda_yaml_is_valid():
    repo_file = Path(__file__).resolve().parents[1] / "veda.yaml"
    cfg = load_config(repo_file)
    assert cfg["ollama"]["brain_model"] == "qwen2.5:7b"
    assert cfg["protected_paths"] == []
