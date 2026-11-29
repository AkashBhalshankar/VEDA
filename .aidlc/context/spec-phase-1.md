# Spec: VEDA Phase 1 - Core chat, files, health, safety

## Goal
Chat with the PC (CLI and local web) about disk usage, junk, duplicates, old files and system health, and clean
up safely: dry run first, approval, Recycle Bin only, and "undo that" restores. Builds on Phase 0 (config, logging,
SQLite, doctor). Plan source: `VEDA.md` sections 6.2, 6.3, 7, 12.

## Personas
- P1 - Owner: talks/types to VEDA to understand and clean the PC and check its health; must never lose data by mistake.

## Stack
- Python 3.12, FastAPI + uvicorn (bound to 127.0.0.1), LangGraph + langchain-ollama (`qwen2.5:7b`) for tool calling,
  psutil (health, processes), Send2Trash (Recycle Bin). Tests: pytest with fakes (no real Ollama, Recycle Bin or user folders).

## Constraints
- Safety layer (VEDA.md section 7) is built and tested before any destructive tool.
- Destructive actions only via `Safety.propose_*()` then `Safety.apply()`; the LLM can only propose, never apply.
- Recycle Bin only; refuse files larger than `safety.max_trash_file_gb`, non-fixed drives, and verify each file landed in the bin.
- Rule-based router answers common commands without the LLM; LLM fallback is optional and degrades gracefully.
- Replies are brief (one line + short list).

## Feature: F1 - Safety layer
- Personas: P1
- Acceptance: `propose_trash(paths)` returns a dry run (paths, sizes, count, total) and stores it in `action_log` with status `proposed`; nothing is touched.
- Acceptance: protected paths are skipped with a reason: Windows, Program Files*, ProgramData, user profile system folders themselves, drive roots, anything inside a git repo, VEDA's own data/log dirs, `protected_paths` from veda.yaml.
- Acceptance: `apply(id)` moves files to the Recycle Bin only, logs results and an inverse (`restore`) operation; a proposal applies once and expires after `safety.proposal_ttl_min`.
- Acceptance: above `safety.second_confirm_files` files or `safety.second_confirm_gb` GB a second confirmation is required; above `safety.max_files_per_apply` it is refused.
- Acceptance: `undo()` restores the last applied action's files from the Recycle Bin to their original paths.
- Acceptance: `propose_kill(pid)` refuses system-critical processes (deny list) and VEDA itself; apply re-checks the process identity.

## Feature: F2 - File tools
- Personas: P1
- Acceptance: disk summary returns drive usage, the largest top-level folders and the largest files, ranked by size.
- Acceptance: junk finder lists temp files, crash dumps and old installers in Downloads (older than configured age) with total size.
- Acceptance: duplicate finder groups files by size, then hash; old-file finder lists files not modified for N days.
- Acceptance: scans skip symlinks/junctions and unreadable folders without failing.

## Feature: F3 - Health and system tools
- Personas: P1
- Acceptance: snapshot reports CPU, RAM, disks, battery and uptime; temperatures and SMART status when available, else "unavailable".
- Acceptance: lists startup apps (registry Run keys and Startup folders) and top processes by memory or CPU.
- Acceptance: "kill <name|pid>" creates an approval-gated kill proposal.

## Feature: F4 - Assistant, router and agent
- Personas: P1
- Acceptance: the rule-based router maps common phrases (disk usage, clean junk, yes/no, undo, health, processes, kill, ...) to intents without the LLM.
- Acceptance: "what's eating my disk?" returns a ranked list; "clean junk" shows a dry run; "yes, do it" applies; "undo that" restores.
- Acceptance: unmatched text goes to a LangGraph tool-calling agent on Ollama; if Ollama is down the reply says so briefly.

## Feature: F5 - Interfaces (CLI chat and local web API)
- Personas: P1
- Acceptance: `python -m veda chat` (REPL, or `--once "text"`) and `python -m veda serve` (FastAPI on 127.0.0.1).
- Acceptance: API: `GET /health`, `POST /chat`, `GET /proposals/{id}`, `POST /proposals/{id}/approve`, `POST /proposals/{id}/reject`, `POST /undo`, and a minimal web chat page at `/` with approval buttons.

## Screen: S1 - Web chat (persona P1, feature F5)
- Purpose: type messages, see brief replies, approve or reject proposals, undo.
- Elements: message list, input box, send button, approval card (count, size, paths preview, Approve / Reject), Undo button.
- States: empty (hint text), loading (sending...), error (server unreachable message).

## Out of scope
- Voice, HUD, RAG, web research (later phases); disabling startup apps and moving/renaming files (later, through the same safety layer).
