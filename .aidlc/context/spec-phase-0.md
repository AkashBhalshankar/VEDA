# Spec: VEDA Phase 0 - Setup

## Goal
Lay the foundation for VEDA (Voice-Enabled Desktop Assistant, see `VEDA.md`): project layout, virtual env,
`veda.yaml` config, logging, SQLite database and a `python -m veda doctor` health check that reports Ollama,
models, free disk and microphone status.

## Personas
- P1 - Owner/Developer: runs VEDA on a CPU-only Windows laptop and needs to know quickly whether the machine is ready (Ollama up, models present, disk space, mic).

## Stack
- Python 3.12 (VEDA.md asks for 3.11; it is not installed on this machine, 3.12 is the closest available and is supported by every planned library). Code stays 3.11-compatible.
- Runtime deps: `PyYAML` (config), `sounddevice` (mic check, optional at runtime). Ollama is reached over HTTP with the stdlib (`urllib`).
- Dev deps: `pytest`, `pytest-cov`, `ruff`.
- Commands: install `pip install -r requirements.txt -r requirements-dev.txt`, test `pytest -q`, check `ruff check .`, coverage `pytest --cov=veda --cov-fail-under=80`.

## Constraints
- No hardcoded user paths; every path configurable in `veda.yaml` and overridable by env var `VEDA_CONFIG`.
- Brief console output; full detail in a rotating log file.
- C: drive is ~98% full: data dir defaults inside the project folder, never under the system drive by default.
- Doctor must never crash: every check returns a status (`ok` / `warn` / `fail`) with a one-line detail.
- Tests are deterministic: no real Ollama, mic or network; use fakes.

## Feature: F1 - Configuration (veda.yaml)
- Personas: P1
- Acceptance: `load_config()` returns built-in defaults when no file exists.
- Acceptance: values from `veda.yaml` are deep-merged over defaults; `VEDA_CONFIG` env var selects another file.
- Acceptance: relative paths resolve against the config file's folder; `~` and `%VAR%`/`$VAR` are expanded.
- Acceptance: invalid YAML or a non-mapping top level raises `ConfigError` with a clear message.

## Feature: F2 - Logging
- Personas: P1
- Acceptance: `setup_logging(cfg)` creates the log dir, writes to a rotating `veda.log`, console shows WARNING+ only by default.
- Acceptance: calling it twice does not duplicate handlers.

## Feature: F3 - SQLite database
- Personas: P1
- Acceptance: `init_db(path)` creates the file and the minimum tables from VEDA.md section 11 (settings, action_log, notes, todos, reminders, expenses, jobs, projects, health_history).
- Acceptance: it is idempotent and records the schema version (`PRAGMA user_version`).
- Acceptance: `get_setting`/`set_setting` round-trip values.

## Feature: F4 - Doctor health check (`python -m veda doctor`)
- Personas: P1
- Acceptance: reports Ollama reachability, required models present (`qwen2.5:7b` brain, optional router), and that the brain model answers a tiny prompt (skippable with `--skip-llm`).
- Acceptance: reports free disk space for the data dir and system drive, `warn` below `disk.min_free_gb`, `fail` below `disk.critical_free_gb`.
- Acceptance: reports microphone status (input device found / none / unknown when `sounddevice` is missing).
- Acceptance: reports config, logging and database status.
- Acceptance: `--json` prints machine-readable results; exit code is 0 when no check failed, 1 otherwise.

## Out of scope
- Agents, tools, safety layer, API, UI, voice pipeline (Phase 1+).
