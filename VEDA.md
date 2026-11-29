# VEDA — Voice-Enabled Desktop Assistant

A free, offline-first, JARVIS-style assistant for a Windows PC. The user talks or types; VEDA understands the PC (files, folders, health), cleans and organizes safely, researches the web, helps with code, and runs routines.

Wake word: **"Hey Veda"**. Owner: Akash (AI Engineer). Build instructions for Claude Code are in section 14.

---

## 1. Goals and non-goals

**Goals**
- Talk or chat with the PC: ask about files, folders, removable/junk files, disk and system health.
- Do tasks by plan: multi-step jobs with approval before anything destructive.
- JARVIS-style HUD dashboard with live CPU/RAM/disk rings, proactive alerts, morning briefing.
- Research mode for startup ideas and ground work (web search, cited reports).
- Dev helper: voice-driven run/test/commit, project memory, error explainer.
- Multilingual: English, Hindi, Telugu (voice in, voice out).
- 100% free and works offline; web features only when internet is available.

**Non-goals for now (parked)**
- IoT / smart-home control.
- Image and video generation (CPU-only machine, too slow).
- Fine-tuning models or building a full replacement for Claude Code.

---

## 2. Hardware and environment constraints (design around these)

- OS: Windows. Laptop, **CPU only (no GPU)**, **24 GB RAM**, 512 GB SSD that is **mostly full**.
- Use the built-in laptop microphone only (no headset); user may be in noisy, crowded places.
- Models already available on the machine and reusable:
  - Ollama with `qwen2.5:7b` (expect roughly 5-10 tokens/sec on CPU).
  - Whisper for speech-to-text.
  - NLLB for Telugu to English translation.
- Consequences:
  - Keep prompts short; stream responses; cache results; use rule-based intent routing before calling the LLM.
  - Lazy-load heavy models (Whisper, embeddings, TTS) and unload when idle to save RAM.
  - Check free disk space before downloading any model or Docker image; keep all data paths configurable (`veda.yaml`).
  - Default reply style is **brief (one line)**; give detail only when asked.

---

## 3. Core principles

1. **Safe by default**: dry-run first, approval before any delete/move/kill, Recycle Bin only (never permanent delete), git-style undo log, protected folders list.
2. **Offline first**: everything core works without internet; online features degrade gracefully.
3. **Local and private**: no data leaves the PC unless the user explicitly runs a web feature.
4. **Honest about uncertainty**: web answers always show sources; the 7B model's claims on facts should be checked against fetched pages.
5. **Modular**: every capability is a tool/plugin with a typed schema so new skills can be added later.

---

## 4. Architecture

```
 Mic -> [DeepFilterNet] -> [Silero VAD] -> [faster-whisper] -> (Telugu? NLLB -> English)
                                                    |
 Typed chat / hotkey / Telegram ---------------------+
                                                    v
                          Intent router (rules first, LLM fallback)
                                                    v
                    LangGraph agent (Ollama qwen2.5:7b, tool calling)
                       |         |          |           |          |
                   PC tools   Files/RAG   Web/Research  Dev tools  Routines
                       |         |          |           |          |
                                  Safety layer (approval, dry-run, undo log)
                                                    v
                         FastAPI backend  <->  HUD UI (React, tray app)
                                                    v
                                  Piper / MMS TTS -> speakers
```

Storage: SQLite (settings, memory, action log, notes, expenses, job tracker), ChromaDB (file/document embeddings), markdown reports on disk.

---

## 5. Tech stack

| Area | Choice |
|---|---|
| Language | Python 3.11 |
| Backend | FastAPI + WebSocket (live HUD data, streaming replies) |
| Agent | LangGraph with Ollama tool calling |
| LLM | `qwen2.5:7b` (brain); optional `qwen2.5:3b` for fast routing; `qwen2.5-coder:7b` for code tasks |
| Embeddings | `nomic-embed-text` via Ollama + ChromaDB |
| STT | faster-whisper (`small`; `medium` optional), Silero VAD |
| Noise | DeepFilterNet (fallback RNNoise) |
| Speaker ID | SpeechBrain ECAPA-TDNN (optional, to ignore other voices) |
| Wake word | openWakeWord (custom "Hey Veda" if trainable) with push-to-talk hotkey fallback |
| TTS | Piper (English, Hindi); Meta MMS (offline) or edge-tts (online) for Telugu |
| Translation | NLLB (Telugu/Hindi to English and back) |
| PC control | psutil, WMI, pywin32, pycaw (volume), screen-brightness-control, send2trash, pyautogui, keyboard, pystray |
| Disk health | smartmontools (`smartctl`) if present, else WMI basic status |
| Web search | SearXNG (Docker, JSON output enabled), trafilatura, Playwright fallback; Brave Search API free tier as backup |
| OCR | RapidOCR or Tesseract |
| Recording | ffmpeg (system audio + mic) |
| Scheduling | APScheduler |
| UI | React + Tailwind in a Tauri tray app (Electron if Tauri is a blocker) |
| Secrets vault | `cryptography` (local encrypted file) |
| Tests | pytest |

---

## 6. Feature modules

### 6.1 Chat and voice
- Text chat panel and voice conversation with the same agent.
- Wake word, push-to-talk hotkey, spoken replies, interrupt ("stop").
- Noisy-place pipeline: noise suppression, VAD, optional voice-ID lock to the owner, push-to-talk, and automatic fallback to typed chat when audio confidence is low.
- Multilingual: Whisper detects language; Telugu goes through NLLB to English, the agent works in English, reply is translated back and spoken.

### 6.2 Files and storage
- Scan disk/folders; largest files; folder size tree.
- Junk finder (temp, cache, old installers, Recycle Bin), duplicate finder (size then hash), old/unused file finder.
- Cleanup proposals with total reclaimable size, then approval-gated move to Recycle Bin.
- Auto-organize Downloads by type/date; batch rename, convert, compress, resize; rename files by content.
- Natural-language file search ("that invoice from last March") plus semantic search (RAG over documents, PDFs, images via OCR).
- "Where did I save that file" finder.
- Optional backup/sync of chosen folders to an external drive or Google Drive.

### 6.3 PC health and system
- CPU, RAM, disk usage, temperatures (where available), battery and power plan, SMART status.
- Startup apps manager and boot-time optimizer; process list and kill (approval gated).
- Windows Update and driver checks; Defender scan trigger and results.
- Network and WiFi speed monitor; "fix my WiFi" guided/voice troubleshooter.
- Crash and error-log explainer (Event Viewer).
- Daily PC report card with a health score (0-100) and trend.
- Proactive alerts (disk > 85%, high temp, memory pressure, pending updates).

### 6.4 Control and productivity
- Voice control: open/close apps, media, volume, brightness.
- Focus mode (closes distractions, silences notifications), Pomodoro and break reminders, 20-20-20 eye rest, water reminders.
- Reminders, calendar entries, to-do and quick notes by voice.
- Clipboard history and clipboard-to-action ("summarize what I copied").
- Voice dictation into any app.
- Calculator, unit and currency converter, password generator, local encrypted password vault.
- Voice expense tracker and budget summary; daily journal by voice.
- Flashcards/quizzes generated from notes.
- Screenshot OCR to text; screen-aware help ("what is this error on my screen?").
- Screen recorder (ffmpeg) with system audio, mic, or both; auto-transcription and notes; meeting recorder with summary.
- Macro recorder: "teach it a routine" and replay by name.
- Time tracker and app-usage analytics; end-of-day summary; "what changed on my PC today" activity log.
- Mode profiles (job-search, coding, study, night) that switch apps and settings in one command.
- Job-search tracker (applications, follow-ups, daily reminders); resume/portfolio updater from project folders; interview-practice mode by voice.

### 6.5 Research mode (startup ideas and ground work)
Pipeline (LangGraph):
1. User gives a topic or startup idea.
2. Planner splits it into sub-questions: market size, competitors, pricing, target users, regulations, risks, tech feasibility.
3. For each sub-question: SearXNG search, fetch top pages, clean text (trafilatura; Playwright for JS-heavy sites).
4. Extract facts per source with the local model; keep source URL and quote snippet.
5. Cross-check across 2-3 sources; flag conflicts and gaps.
6. Write a cited markdown report to `reports/<topic>-<date>.md` with summary, findings, competitor table, risks, open questions, and next steps.
7. Offer follow-up deep dives on flagged gaps.

Also: news and job-alert digests, price/stock tracking, page-change monitoring, offline cache of past searches, direct lookups for Wikipedia, GitHub, and docs sites.

### 6.6 Dev mode
- Voice/chat commands to run, test, commit, and push in the active project; open the right project in VS Code.
- Git checkpoint before any automated edit; undo by voice.
- Terminal error explainer (reads the last error and explains the fix).
- Auto-generate README/docs for repos; standup and progress summaries from git history; Git repo tracker.
- Project memory: remembers repos, stack, past decisions.
- Ollama model manager: list, pull, switch, and benchmark local models on this laptop.
- Optional bridge to a coding assistant: headless `claude -p "<request>"` in the project folder, or the free route using Continue/Cline pointed at local Ollama; a router chooses the model so the user never selects one manually.
- Local models on CPU are weaker on large multi-file work: split big tasks into small steps with a repo map and retrieval of only relevant files.

### 6.7 Automation and integrations
- Scheduled routines: morning briefing, nightly cleanup proposal (never auto-deletes), weekly report.
- Morning briefing: health score, pending alerts, job follow-ups, calendar and Pomodoro blocks, new Downloads, top news.
- Telegram bot for mobile control and notification digest.
- Plugin system: drop a Python file with a tool schema into `veda/plugins/` to add a skill.
- Game/performance booster mode; auto theme/wallpaper by time of day.
- Face unlock or voice-ID security (optional, later).

---

## 7. Safety layer (must be built before any destructive tool)

- Every destructive action goes through `safety.propose()` then `safety.apply()`.
- Dry-run output lists exact paths, sizes, and counts; the user approves by voice ("yes, do it") or button.
- Only Recycle Bin via `send2trash`; never permanent deletion.
- Protected paths (never touched without an explicit override): `C:\Windows`, `C:\Program Files*`, `C:\ProgramData`, user profile system folders, any folder containing `.git`, anything the user adds to `protected_paths` in `veda.yaml`.
- SQLite action log: timestamp, tool, arguments, result, and an inverse operation for moves/renames so "undo that" works.
- Process kill: never kill system-critical processes (maintain a deny list).
- Rate-limit bulk operations; require a second confirmation above a threshold (for example more than 500 files or more than 5 GB).

---

## 8. Voice pipeline details

- Capture 16 kHz mono from the default input device.
- DeepFilterNet denoise, then Silero VAD to cut speech segments.
- Optional speaker verification: enroll the owner once (a few sentences); ignore segments below similarity threshold.
- Wake word detection always on (low CPU); push-to-talk hotkey (configurable, default `Ctrl+Space`) always works.
- faster-whisper `small` with language auto-detect; low confidence triggers "Didn't catch that, say again or type it."
- TTS speaks short replies by default; long outputs are shown on screen and summarized aloud.
- Latency budget target: speech end to first spoken word under 6 seconds on this CPU for simple commands (rule-based router handles common commands without the LLM).

---

## 9. UI and UX

- **Boot screen** (launch with Windows, optional): animated ring, "Initializing Veda...", quick checks (Ollama, mic, disk, internet), spoken "Good evening, Akash, all systems online", then fade into the HUD.
- **HUD dashboard**: live CPU, RAM, and disk rings (update every ~2 s over WebSocket), health score, proactive alerts with action buttons ("Clean 12 GB", "Review first"), morning briefing card, listening indicator.
- **Floating orb** (always-on-top, hotkey) for quick voice or chat; system tray icon with quick actions.
- **Chat panel** with streaming replies, approval cards for destructive actions, and a diff/preview view for file proposals.
- Style: flat, clean, smooth micro animations, dark and light themes; rings use teal (CPU), amber (RAM), coral (disk). No heavy glow effects.
- Reference preview shown in chat: three rings, alerts card, briefing card, and a "Listening for Hey Veda" chip.

---

## 10. Suggested project structure

```
veda/
  VEDA.md                  # this file
  veda.yaml                # config: paths, models, hotkeys, protected_paths, thresholds
  pyproject.toml
  veda/
    main.py                # entrypoint, starts backend + services
    api/                   # FastAPI routes, websocket
    agent/                 # LangGraph graph, router, prompts, tool registry
    tools/
      files.py  health.py  system.py  search_files.py
      web.py  research.py  dev.py  productivity.py  media.py
    safety/                # propose/apply, protected paths, undo log
    voice/                 # capture, denoise, vad, stt, wake, tts, translate
    rag/                   # indexer, chroma store, retrieval
    scheduler/             # routines, briefing
    plugins/               # user-added skills
    db/                    # sqlite models and migrations
  ui/                      # React + Tailwind, Tauri shell
  docker/searxng/          # compose + settings.yml (json enabled)
  reports/                 # generated research reports
  tests/
```

---

## 11. Data model (SQLite, minimum)

- `settings(key, value)`
- `action_log(id, ts, tool, args_json, result_json, undo_json, status)`
- `notes(id, ts, text, tags)`, `todos(...)`, `reminders(...)`
- `expenses(id, ts, amount, category, note)`
- `jobs(id, company, role, status, applied_on, followup_on, link, notes)`
- `projects(id, path, stack, notes)` for dev memory
- `health_history(ts, cpu, ram, disk, temp, score)`

---

## 12. Build phases and acceptance criteria

**Phase 0 — Setup**
- Repo, venv, `veda.yaml`, logging, SQLite, health check that Ollama and `qwen2.5:7b` respond.
- Done when: `python -m veda doctor` reports Ollama, models, free disk, and mic status.

**Phase 1 — Core chat, files, health, safety**
- Safety layer first, then FastAPI + LangGraph agent with tool calling, CLI/web chat.
- Tools: disk scan, largest files, junk/duplicate/old finders, cleanup proposal and approval, CPU/RAM/disk/temp/SMART, startup apps, process list/kill.
- Done when: "what's eating my disk?" returns a ranked list; "clean junk" shows a dry run, deletes to Recycle Bin only after approval, and "undo that" restores.

**Phase 2 — Voice**
- Capture, denoise, VAD, Whisper, push-to-talk, Piper TTS, Telugu via NLLB.
- Done when: a spoken English and a spoken Telugu command both work end to end in a moderately noisy room, with typed fallback.

**Phase 3 — HUD and boot screen**
- React HUD with live rings, alerts, briefing card, orb, tray app, boot sequence.
- Done when: rings update live, an alert's button triggers a proposal, and the app launches from the tray.

**Phase 4 — File intelligence (RAG)**
- Incremental indexer (docs, PDFs, text, OCR for images), natural-language and semantic file search.
- Done when: "find the invoice from March" returns the right file in the top 3 on a test set.

**Phase 5 — Web and research mode**
- SearXNG in Docker, `web_search` tool, page fetch/clean, research pipeline with cited reports.
- Done when: a startup-idea prompt produces a saved markdown report with at least 8 distinct sources and flagged gaps.

**Phase 6 — Productivity pack**
- Reminders, notes, to-do, Pomodoro, expenses, journal, clipboard history, OCR, screen recorder, vault, job tracker, converters, download organizer.

**Phase 7 — Dev mode**
- Project memory, voice run/test/commit, git checkpoints, error explainer, README generator, model manager and benchmark, optional bridge to a coding assistant.

**Phase 8 — Automation and polish**
- Scheduler (morning briefing, weekly report, nightly cleanup proposal), Telegram bot, Defender and update checks, plugin system, mode profiles, macro recorder, optional voice-ID and face unlock.

---

## 13. Risks and mitigations

- **Slow CPU inference**: rule-based router for common commands, short prompts, streaming, smaller model for routing, cache.
- **Low disk space**: check space before installs, configurable data dir, offer to run cleanup first, avoid unnecessary heavy downloads (prefer smaller models).
- **Docker weight on Windows**: if Docker Desktop is too heavy, run SearXNG under WSL or fall back to DuckDuckGo plus Brave API.
- **Google blocks SearXNG**: it falls back to Bing/DuckDuckGo automatically; keep Brave free-tier key as backup.
- **7B hallucination on web facts**: always fetch real pages, cite, cross-check across sources, and show source links for numbers.
- **Telugu quality**: NLLB bridge plus short, simple replies; allow typed correction.
- **Wake word accuracy for a custom name**: keep push-to-talk as the reliable path.
- **Destructive mistakes**: the safety layer in section 7 is mandatory and tested.

---

## 14. Instructions for Claude Code (read first)

1. Read this whole file, then summarize your understanding and the Phase 0 and Phase 1 plan before writing code.
2. Build **one phase at a time**, in order. Do not start a phase until the previous phase's acceptance criteria pass.
3. Implement the **safety layer before any tool that modifies files or processes**.
4. Use `pathlib`, Windows-safe paths, and no hardcoded user paths; everything configurable in `veda.yaml`.
5. Write pytest tests for the safety layer, file finders (using temp dirs), and the intent router. Never run destructive tools against real user folders during development; use fixtures.
6. Prefer small, readable code with basic syntax and clear logic; add short docstrings; keep dependencies minimal and free/open source.
7. Before installing any large dependency or model, check free disk space and tell the user the size.
8. Keep replies and logs brief; surface blockers early instead of guessing.
9. After each phase: update a `CHANGELOG.md`, give a short demo script of how to try it, and list any decisions that need the user's input.
10. If a library or approach in this plan does not work on Windows CPU-only, propose the closest free alternative and explain the trade-off in one or two lines.

---

## 15. Open decisions for the user

- Exact wake-word approach: train a custom "Hey Veda" or rely on push-to-talk plus a generic wake word.
- Tauri vs Electron for the tray app (default: Tauri).
- Docker Desktop vs WSL for SearXNG given limited disk space.
- Whether to enable optional voice-ID and face unlock.
- Which dev-mode bridge to use first: free Continue/Cline with local Ollama, or headless Claude Code with the user's plan.
