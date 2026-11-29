# Changelog

## Phase 1 - Core chat, files, health, safety (2026-11-29)
- Safety layer: propose -> approve -> apply -> undo, Recycle Bin only (Send2Trash), action log in SQLite,
  protected paths, git-repo protection, second confirmation above 500 files / 5 GB, hard cap per apply,
  proposal expiry, process kill deny list with PID-reuse check.
- Undo restores from the Recycle Bin by reading its `$I`/`$R` records; every trashed file is verified in the bin.
- File tools: disk summary, largest files, junk (temp, crash dumps, old installers), duplicates (size -> hash),
  old files.
- Health tools: CPU, RAM, disks, battery, uptime, temperatures, SMART (smartctl or Get-PhysicalDisk),
  startup apps, top processes.
- Rule-based intent router + LangGraph tool-calling agent on Ollama (LLM can only propose, never apply).
- `python -m veda chat` (REPL / `--once`) and `python -m veda serve` (FastAPI + web chat, localhost only,
  CSRF header and Host checks).
- Decision: `safety.ignore_git_at: ["~"]` because the home folder contains an empty `.git`, which would
  otherwise protect the whole profile (including %TEMP%).
- pytest upgraded to 9.0.3 (security fix).

## Phase 0 - Setup (2026-11-29)
- Project layout, `pyproject.toml`, pinned `requirements*.txt`, venv instructions.
- `veda.yaml` config with defaults, deep merge, path expansion, `VEDA_CONFIG` / `OLLAMA_HOST` overrides.
- Logging: rotating `logs/veda.log`, console shows warnings only.
- SQLite `data/veda.db` with the minimum schema from VEDA.md section 11 and versioned migrations.
- `python -m veda doctor` (`--json`, `--skip-llm`): config, logging, database, Ollama, models,
  model reply, free disk, microphone.
- pytest suite (fakes for Ollama/mic/disk), ruff, GitHub Actions CI.
- Decision: Python 3.12 instead of 3.11 (3.11 is not installed; 3.12 is supported by all planned libraries).
