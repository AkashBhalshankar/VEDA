# VEDA - Voice-Enabled Desktop Assistant

Free, offline-first, JARVIS-style assistant for a Windows PC. The full plan is in [VEDA.md](VEDA.md);
progress is tracked in [CHANGELOG.md](CHANGELOG.md).

**Current state: Phase 0 (setup)** - config, logging, SQLite and a health check.

## Requirements
- Windows 10/11, Python 3.11+ (developed on 3.12)
- [Ollama](https://ollama.com) with `qwen2.5:7b` (`ollama pull qwen2.5:7b`); `qwen2.5:3b` optional for fast routing

## Setup
```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
pip install -e .
```

## Health check
```powershell
python -m veda doctor             # full check, incl. a tiny test prompt to qwen2.5:7b
python -m veda doctor --skip-llm  # faster: skip the test prompt
python -m veda doctor --json      # machine-readable
```
Reports config, logging, database, Ollama, models, model reply, free disk (data drive and system drive)
and microphone. Exit code is `0` when nothing failed, `1` otherwise. Warnings (for example the optional
router model, or low disk space) do not fail the check.

## Configuration
All settings live in [veda.yaml](veda.yaml): paths (data, logs, reports, db), Ollama host and models,
disk thresholds, hotkeys and `protected_paths`. Relative paths resolve against the config file's folder;
`~` and environment variables are expanded. Use another file with `--config path` or `VEDA_CONFIG`.
`OLLAMA_HOST` overrides the Ollama host (see [.env.example](.env.example)).

Runtime data goes to `data/` (SQLite `veda.db`) and `logs/` (`veda.log`, rotating) by default.

## Tests
```powershell
ruff check .
pytest -q --cov=veda --cov-fail-under=80
```
Tests never touch the real Ollama, microphone or user folders; they use fakes and temp dirs.

## Layout
```
veda/          package: config.py, log.py, doctor.py, main.py, db/
tests/         pytest suite
veda.yaml      configuration
.aidlc/        AIDLC workflow kit (spec in .aidlc/context/spec.md)
```
