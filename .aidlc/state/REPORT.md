# AIDLC report - VEDA

## Phase 8 (Automation and polish)

| Phase | Result |
|---|---|
| intake | VEDA.md 6.7 and Phase 8: scheduled routines, Telegram bot, Defender and update checks, plugin system, mode profiles, macro recorder; voice-ID / face unlock are optional-later and left out |
| build | `veda/auto/{routines,winsec,modes,macros,plugins,telegram,actions}.py`, 11 tools + plugin tools, router rules, `routines/modes/plugins/telegram` config, server wiring (HUD notice, speech, phone forward), `plugins/README.md` + example |
| unit / integration tests | 848 Python total (+61 in `test_auto.py`), 19 UI; coverage 94% |
| system test | Real Defender status (1.2 s), real Windows Update check (12 s, none pending), real briefing from the live HUD data, real weekly report from the live database. Telegram is tested with a fake HTTP layer only (no bot token available) |
| heal | macro name kept the word "called"; "run tidy" without the word routine is not a macro (by design); stray backspace characters from shell quoting removed |
| review | nightly routine only suggests; scan and mode-with-close need approval; macros replay through the assistant so safety approvals remain; Telegram answers only the configured chat, refuses approvals by default, token kept out of logs; plugins are the owner's own code (documented); mode targets come only from veda.yaml, never from chat |
| quality_gate | ruff clean; no new dependencies |
| deploy | git push + GitHub Actions CI |

## Phase 5 (Web and research mode)

| Phase | Result |
|---|---|
| intake | VEDA.md Phase 5: `web_search`, page fetch/clean, research pipeline with cited reports; done when a startup-idea prompt saves a markdown report with >= 8 distinct sources and flagged gaps. Deviation: DuckDuckGo is the default backend (Docker is not installed and C: is nearly full); SearXNG and Brave stay optional |
| build | `veda/web/{search,fetch,research,actions,llm}.py`, 6 tools, router rules, `web:` config section, deps ddgs/trafilatura/httpx |
| unit / integration tests | 786 Python total (+25 in `test_web.py`, all offline with fakes), 19 UI; coverage 94% |
| system test | Real run, "startup ideas for college students in India using AI": 14 pages from 14 different sites, 6 gaps flagged, saved report, 356 s on the CPU-only laptop with the local 7B model; live search through the router |
| heal | DuckDuckGo region `wt-wt` resolved to a non-existent host -> `us-en`; long queries returned nothing -> retried shorter with pauses; model repeated citations, wrote citation-only bullets and echoed the idea template -> bullets rebuilt, clutter dropped; topic kept a leading "for" |
| review | fetch refuses non-http(s), localhost, LAN, link-local/metadata addresses, also after each redirect; size/time limits; web text only reaches the model as numbered excerpts with an instruction to ignore embedded instructions and no tools; every citation is checked against real excerpts and unsupported figures are flagged; `web.enabled: false` keeps it offline; search words leave the PC (documented) |
| quality_gate | ruff clean; new dependencies ddgs, trafilatura |
| deploy | git push + GitHub Actions CI |

## Phase 7 (Dev mode)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` (F1 projects, F2 git safety net, F3 tests + errors, F4 docs/models/assistant bridge; P1); Phase 6 spec archived as `spec-phase-6.md` |
| build | `veda/dev/{projects,git,runner,explain,docs,models,actions}.py`, 19 tools (hidden from the LLM), router rules, reviewed `task` action type in `veda/safety/core.py`, HUD notice banner |
| unit / integration tests | 758 Python (+110 in `test_dev.py`, real git repos and a real bare remote), 19 UI; coverage 95% |
| system test | Live server on a scratch repo: add project, checkpoint, restore dry run -> yes -> undo, commit -> yes -> undo, tests, standup, model list; real local-model error explanation (15 s) |
| heal | `git init` in the home folder made every temp project look like a repo -> a project counts only if it is its own repo root; pytest -q summaries (no "=====") were not parsed; "commit with message X" kept the word "message"; checkpoint label dropped "before"; two notes in a row overwrote each other (stale copy); `??` status shown raw; library detection missed requirements without versions; undo of a restore could not remove re-created files -> reported instead |
| review | checkpoints use a temporary index and hidden refs (branches, staging area, files untouched, tested); restore never deletes; commit excludes secret-looking files even if already staged; push never forces and needs two confirmations; test runner is whitelisted with no shell; assistant bridge is off by default and says that the request text is sent out; only registered projects are touched |
| quality_gate | ruff clean; no new dependencies |
| deploy | git push + GitHub Actions CI |

## Phase 6 slice C (Clipboard, vault, converters, download organizer, screen text)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` slice C; screen recorder left out (heavy video tooling), vault kept terminal-only so secrets never pass through voice, chat or the LLM |
| build | `veda/productivity/{clip,extras}.py`, `veda/tools/{convert,organize,screen}.py`, `veda/vault.py`, safe `move` action in `veda/safety/core.py`, 8 tools, router rules, `veda vault`, clipboard monitor in the server, schema v4 |
| unit / integration tests | 651 passed (+125 in `test_productivity_c.py`), coverage 95% |
| system test | Real Downloads dry run (organizer moved nothing), real Windows clipboard round trip, real screen OCR (2,056 characters, ~12.6 s), real scrypt vault (0.5 s create/unlock) |
| heal | dry run listed an Office lock file (`~$...docx`) -> skipped; a file name (`invoice_march_2024.pdf`) looked like a password to the clipboard filter; a clipboard read error dropped that copy for good -> retried on the next tick; pydantic warned about a tool parameter named `copy` -> `to_clipboard` |
| review | the organizer never overwrites (name clash re-checked at apply time), never leaves the Downloads drive, undo checks both ends; clipboard skips password-manager and secret-like text and is capped and expiring; vault file holds nothing in clear text, atomic writes, tamper = wrong-passphrase error; screenshots stay in memory |
| quality_gate | ruff clean (long test data tables exempt from E501); pip-audit 0 known vulnerabilities; new dependency cryptography |

## Phase 6 slice B (Expenses, journal, preparation tracker, autostart)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` slice B, changed by the owner: preparation tracker instead of the job tracker; start VEDA at Windows login |
| build | `veda/productivity/{ledger,prep,more}.py`, 12 tools, router rules, `veda/autostart.py` + `veda autostart on/off/status`, schema v3, briefing lines |
| unit / integration tests | 526 passed (+78 in `test_productivity_b.py`, autostart in `test_cli.py`), coverage 94% |
| system test | Autostart installed in the real Startup folder (launcher waits 15 s, then runs `scripts/VEDA.vbs`) |
| heal | "I spent 20 minutes walking" was read as an expense -> amounts followed by a time unit are not money; "15 March" without "on" was not a date; "preparing" lost its "prep" prefix; "add topics" added a topic called "s" |
| review | all data local; autostart is one visible file, removable with one command |
| quality_gate | ruff clean; no new dependencies |

## Phase 6 slice A (Reminders, notes, to-dos, focus timer)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` (F1 times, F2 reminders/notes/to-dos, F3 focus timer, F4 delivery; P1); Phase 4 spec archived as `spec-phase-4.md` |
| plan | slice A of Phase 6 (B: expenses/journal/jobs, C: clipboard/vault/converters/organizer follow) |
| build | `veda/productivity/{timeparse,store,pomodoro,scheduler,actions}.py`, 12 tools, router rules, `Notifier` + scheduler in the server, HUD banner, briefing lines, schema v2 |
| unit / integration tests | 448 passed (95 new in `test_productivity.py`), UI 19 passed, coverage 94% |
| system test | Live server: "remind me in 1 minute to test the reminder" fired on time (closed in the DB), to-do/note/pomodoro by chat API |
| heal | live test found the word "reminder" stripped from the message ("test the") -> prefixes only removed where they act as commands; a past weekday time ("Monday at 9" on Monday 10:00) now means next week; router order (add-to-do before list-to-do, productivity before "cancel") |
| review | all data local; reminders are plain text in SQLite; delivery failures are logged and never stop the scheduler; downtime does not replay missed repeats |
| audit | covers markers: F1-F4 + P1 in test_productivity.py |
| quality_gate | ruff clean; no new dependencies |
| deploy | git push + GitHub Actions CI |

## Phase 4 (File intelligence / RAG)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` (F1 extraction/chunking, F2 incremental index, F3 hybrid search, F4 tools + voice; P1); Phase 3 spec archived as `spec-phase-3.md` |
| plan | `.aidlc/state/phase-4-plan.json` (T1-T6, done) |
| build | `veda/rag/{extract,chunk,embed,store,indexer,search,service}.py`, tools `search_files`/`index_files`/`index_status`, router rules, `veda index` / `veda find`, doctor check for the embedding model |
| unit / integration tests | 353 passed (78 new in `test_rag.py`, 8 real-model in `test_rag_real.py`), coverage 93% (gate 80%) |
| system test | Real nomic-embed-text: "find the invoice from March" ranks `invoice_march_2024.pdf` first; meaning-only questions ("paper about borrowing money from the bank" -> loan agreement, "my CV" -> resume, "bill for power" -> electricity bill, "what did I buy for coffee" -> OCR'd receipt photo) land in the top 3; an unrelated question returns nothing. Real PC: Downloads/Documents indexed read-only, "find my resume" returns the resume PDF first |
| heal | UTF-16 "decoded" any even-length bytes -> only with a BOM; unrelated queries returned weak semantic matches -> measured similarities (related 0.6-0.8, unrelated 0.4-0.55) and set `min_similarity` 0.55; CPU embedding is ~1.5 chunks/s -> only the first 40 passages per file get vectors, the rest stay keyword-searchable; build folders (dist, target, ...) and lock files skipped; router: file-search rules placed after the PC rules so "find what's eating my disk" stays a disk question |
| review | Read-only (tested: file mtimes/sizes unchanged), secrets/hidden/system/build folders and VEDA's own data never indexed, junctions not followed, a missing root (unplugged drive) never wipes its index, FTS queries quote user text (no FTS syntax injection), one background run at a time |
| audit | covers markers: F1-F4 + P1 in test_rag.py and test_rag_real.py |
| quality_gate | ruff clean; pip-audit 0 known vulnerabilities (pypdf 7.2.0, python-docx 1.2.0, rapidocr-onnxruntime 1.4.4 added) |
| deploy | git push + GitHub Actions CI |

Decision (VEDA.md 14.10): vectors live in SQLite (float32 blobs + numpy cosine) next to FTS5 instead of ChromaDB: no extra heavy dependency, atomic incremental updates, one file, keyword search still works if Ollama is down.

Acceptance (VEDA.md Phase 4): "find the invoice from March" returns the right file in the top 3 on a test set - PASS (rank 1 with real embeddings).

## Phase 3 (HUD and boot screen)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` (F1 score/alerts/briefing, F2 live updates + voice state, F3 HUD, F4 boot/orb/tray; S1-S3; P1) |
| plan | `.aidlc/state/phase-3-plan.json` (T1-T7, done) |
| build | `veda/hud.py`, `veda/tools/alerts.py`, `veda/api/hub.py`, API/WebSocket, `ui/` React HUD, Electron tray app, Tauri shell |
| unit / integration tests | Python 197+ passed (93% coverage); UI 15 passed (vitest) |
| system test | Real PC: /ws streams metrics every ~2 s; headless Edge: rings live, alert "Clean junk" -> real dry run + approval card (rejected, nothing changed); boot screen -> greeting -> HUD; tray app: starts backend, HUD + always-on-top orb visible, close hides to tray, tray click shows, orb toggle, orb click opens HUD, foreign navigation blocked, Quit stops backend |
| heal | greeting said "afternoon" after midnight; narrow-screen layout; HudService needed db init; Git Bash link.exe shadowing; hidden-window launch style (VBS style 0); boot/briefing effects re-running |
| review | WebSocket origin + host checks; alert endpoint whitelist; CSP on HUD; sandboxed Electron renderers; preload bridge only for the local origin |
| audit | covers markers: F1/F2/S1-S3 test_hud.py; F3/F4/S1-S3 hud.test.jsx; F4 electron.test.js |
| quality_gate | see final run below |
| deploy | git push + CI (python, ui, tauri-shell compile) |

Acceptance (VEDA.md Phase 3): rings update live - PASS; an alert's button triggers a proposal - PASS; the app launches from the tray - PASS (Electron tray app; Tauri blocked by missing Windows SDK, per plan fallback).

## Phase 2 (Voice)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` (F1 audio/denoise/VAD, F2 STT routing, F3 translation+TTS, F4 pipeline+CLI; P1) |
| plan | `.aidlc/state/phase-2-plan.json` (T1-T6, done) |
| build | `veda/voice/*`, `veda voice` CLI, doctor voice check, `scripts/` model setup |
| unit / integration tests | 178 passed (incl. 3 real-model tests, skipped in CI), coverage 93% |
| system test | Piper-spoken commands with added noise (~11-13 dB SNR): English and Telugu heard, answered and spoken correctly; real speaker playback ok |
| latency | speech end -> first audio (warm): English ~2.4 s; Telugu ~6.2 s auto, ~5.4 s with `voice.language: te` (target < 6 s) |
| heal | av 19 incompatible with faster-whisper -> av 16.1; router missed "How was my computer" and "disc" -> widened rules + tests; zero-time display bug |
| review | Streamed TTS so first words start early; queue cleared on interrupt; models only under models_dir (no C: downloads) |
| audit | covers markers: F1-F4 + P1 in test_voice.py, P1/F2-F4 in test_voice_real.py |
| quality_gate | ruff clean; pip-audit 0 vulns; policies 0 violations on tracked files (model files are gitignored; kit scanner ignores .gitignore) |
| deploy | git push + GitHub Actions CI |

Acceptance (VEDA.md Phase 2): spoken English and Telugu commands work end to end with background noise, typed fallback - PASS on recorded/synthetic speech. Live microphone test with the owner's voice is pending (needs the user).

## Phase 1 (Core chat, files, health, safety)

| Phase | Result |
|---|---|
| intake | `.aidlc/context/spec.md` (F1 safety, F2 files, F3 health, F4 assistant, F5 interfaces; S1 web chat; P1) |
| plan | `.aidlc/state/phase-1-plan.json` (T1-T10, done) |
| build | `veda/safety`, `veda/tools`, `veda/agent`, `veda/api`, CLI `chat`/`serve`, `design/S1-web-chat.md` |
| unit / integration tests | 141 passed, coverage 92% (gate 80%) |
| system test | Real PC: "what's eating my disk?" ranked list (28 s, read-only); clean junk -> yes -> undo with the real Recycle Bin on scratch files, 3/3 runs; LLM fallback answered via a tool call (~50 s); server bound to 127.0.0.1 |
| heal | System test found a missed Recycle Bin record on first move -> added polling + kept unverified items in undo; test added |
| review | Added CSRF header + Host checks to the API; added MemCompression, llama-server.exe to the kill deny list |
| audit | covers markers: F1 test_safety, F2 test_files, F3 test_health, F4 test_router/test_assistant, F5+S1 test_api, P1 journey test_assistant |
| quality_gate | policies: 0 violations; ruff clean; pip-audit: pytest 8.3.4 vuln -> 9.0.3, now 0 known vulnerabilities |
| deploy | git push - waiting for a remote URL |

Acceptance (VEDA.md Phase 1): ranked disk list; "clean junk" dry run; Recycle Bin only after approval; "undo that" restores - PASS.

## Phase 0 (Setup)
45 tests, `python -m veda doctor` reports Ollama, models, disk, mic - PASS. Spec: `.aidlc/context/spec-phase-0.md`.
