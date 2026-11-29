# Changelog

## Phase 0 - Setup (2026-11-29)
- Project layout, `pyproject.toml`, pinned `requirements*.txt`, venv instructions.
- `veda.yaml` config with defaults, deep merge, path expansion, `VEDA_CONFIG` / `OLLAMA_HOST` overrides.
- Logging: rotating `logs/veda.log`, console shows warnings only.
- SQLite `data/veda.db` with the minimum schema from VEDA.md section 11 and versioned migrations.
- `python -m veda doctor` (`--json`, `--skip-llm`): config, logging, database, Ollama, models,
  model reply, free disk, microphone.
- pytest suite (fakes for Ollama/mic/disk), ruff, GitHub Actions CI.
- Decision: Python 3.12 instead of 3.11 (3.11 is not installed; 3.12 is supported by all planned libraries).
