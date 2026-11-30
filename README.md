# VEDA - Voice-Enabled Desktop Assistant

Free, offline-first, JARVIS-style assistant for a Windows PC. The full plan is in [VEDA.md](VEDA.md);
progress is tracked in [CHANGELOG.md](CHANGELOG.md).

**Current state: Phase 3** - a HUD with live CPU/RAM/disk rings, health score, alerts and briefing, a floating
orb and a tray app; talk or type to VEDA (English, Telugu, Hindi) about disk usage, junk, duplicates, old files
and PC health; safe cleanup (dry run -> approval -> Recycle Bin -> undo). Everything runs offline.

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

## Chat
```powershell
python -m veda chat                              # terminal chat (type 'help')
python -m veda chat --once "what's eating my disk?"
python -m veda serve                             # web chat at http://127.0.0.1:8765/
```
Common commands are answered by a rule-based router (instant, no LLM): "what's eating my disk?",
"largest files in D:\\", "show junk", "clean junk", "find duplicates", "old files", "system health",
"temperatures", "disk health", "startup apps", "top processes", "kill notepad". Anything else goes to
`qwen2.5:7b` via a LangGraph tool-calling agent (slower on CPU, ~30-60 s).

### Safety
- Cleanup and kill commands only create a **dry run**. Nothing changes until you say "yes, do it" (or click
  Approve). Big jobs (> 500 files or > 5 GB) need "confirm again".
- Files go to the **Recycle Bin only**; "undo that" restores the last action from the bin.
- Never touched: Windows, Program Files, ProgramData, profile system folders, anything inside a git repo,
  VEDA's own data, and your `protected_paths`. System-critical processes can't be killed.
- Every proposal, approval and undo is logged in the SQLite `action_log` table.
- The web API answers only `localhost` and requires an `X-VEDA: 1` header on POSTs (blocks other websites).

## HUD and tray app
```powershell
cd ui; npm install; npm run build; cd ..     # once (and after UI changes)
scripts\VEDA.vbs                             # tray app: starts the backend, HUD window, floating orb
python -m veda serve --voice                 # or just the backend: HUD at http://127.0.0.1:8765/hud/
```
- HUD: live rings (CPU teal, RAM amber, disk coral) every 2 s over WebSocket, health score 0-100 with reasons,
  alerts with action buttons (e.g. "Clean junk" -> dry run -> Approve), briefing card, chat with approval cards
  and Undo, listening chip, dark/light theme.
- Boot screen runs quick checks (backend, Ollama, mic, disk, internet, voice), speaks the greeting and fades in.
- Orb: small always-on-top circle in the bottom-right corner showing the voice state; click it to open the HUD.
- Tray icon: left-click opens the HUD; menu has Open HUD, Show / hide orb, Quit (also stops the backend it
  started). Closing the HUD keeps VEDA in the tray. To launch with Windows, put a shortcut to
  `scripts\VEDA.vbs` in `shell:startup`. `VEDA_HOME` / `VEDA_PYTHON` override the project folder / Python.
- The tray app is Electron (`ui/electron`), the plan's fallback: Tauri needs the Windows SDK, which this laptop
  lacks (installing it puts ~3 GB on C:). The Tauri shell (`ui/src-tauri`) is kept and compiled in CI; to use
  it, install the Windows SDK and run `cd ui; npx tauri build --no-bundle` from PowerShell.

## Reminders, notes, to-dos, focus timer
Say or type: "remind me at 5 pm to call the bank", "remind me every weekday at 8 to stretch", "set a timer for
10 minutes", "take a note: parked on level 2", "add buy milk to my to-do list", "what's on my to-do list",
"mark buy milk as done", "start a pomodoro". Reminders pop up on the HUD and are spoken while VEDA is running.

## Preparation tracker, expenses, journal
"Start preparing for the GATE exam by 15 March", "add topics algebra, calculus and probability", "I studied algebra
for 45 minutes", "mark calculus as learned", "how is my preparation going", "what should I study next". Also:
"spent 200 on lunch", "how much did I spend this month", "journal: ...", "read my journal".

## The HUD

- Open it from the tray icon (or http://127.0.0.1:8765/hud/). Seven screens (keys 1-7); say "show me the system
  screen" or just ask about something and the right screen comes up. Press `/` to type a command when muted.
- Pick the colour at the bottom right (Arc blue, Stark gold, Violet). There is no chat box by design.

## Automation

- Routines: morning briefing, nightly cleanup suggestion (never deletes), weekly report. Say "scheduled routines".
- "is defender on", "run a defender scan", "check for windows updates".
- Modes: "switch to study mode", "night mode", "gaming mode" (edit `modes:` in `veda.yaml`).
- Taught routines: "teach you a routine called X" ... "stop recording" ... "run the X routine".
- Plugins in `plugins/`; optional Telegram bot (`telegram:` in `veda.yaml`).

## Web and research

- "search the web for best laptops under 50000", "summarize https://...", "research solid state batteries",
  "startup ideas for college students in India". Research runs in the background and saves a cited markdown report
  with the gaps flagged in `reports/` ("show my reports").
- Works without Docker or an account (DuckDuckGo). Optional: your own SearXNG or a Brave key in `veda.yaml` (`web:`).
  Set `web.enabled: false` to keep VEDA completely offline.

## Dev mode
"Add project D:\code\myapp", "run the tests", "make a checkpoint", "restore the checkpoint", "commit my changes",
"push my changes" (two yeses), "explain this error", "what did I do yesterday", "generate a README", "list my
models", "benchmark my models", "switch to model qwen2.5:3b". Every change is a dry run first and can be undone.

## Clipboard, converters, downloads, screen, vault
"What did I copy", "copy item 2 again", "convert 5 km to miles", "what is 15 percent of 2400", "organize my
downloads" (dry run first; "undo that" puts files back), "read my screen". Passwords: `python -m veda vault init`,
then `vault add github` / `vault get github` (typed passphrase, secret copied for 20 seconds, never spoken or logged).

## Start with Windows
`python -m veda autostart on` (turn off with `autostart off`): VEDA starts 15 seconds after you log in.

## Find your files
```powershell
ollama pull nomic-embed-text                  # once (~270 MB, stored where your Ollama models are)
python -m veda index                          # builds the index of rag.roots (Documents, Desktop, Downloads)
python -m veda find the invoice from March    # or say: "Hey Veda, find the invoice from March"
```
Add your own folders under `rag:` in `veda.yaml` (for example `"D:/Work"`). Indexing is read-only, runs in the
background (also by voice: "index my files") and only re-reads files that changed. Passwords, keys, `.env`
files, hidden and build folders are never indexed.

## Voice
Hands-free by default: say **"Hey Veda"** (chime), then talk. "Hey Veda, keep listening" lets you chat without the
wake word until you say "go to sleep". **Mute** with the HUD button, **Ctrl+Alt+M**, the tray menu or "mute
yourself". VEDA speaks like JARVIS (`persona: jarvis`, `address: sir` in `veda.yaml`; `persona: friendly` for casual).
```powershell
python scripts\setup_voice_models.py          # once: Whisper base/small + Piper voices (~0.8 GB)
powershell -ExecutionPolicy Bypass -File scripts\convert_models.ps1   # once: Telugu Whisper + NLLB
python -m veda voice                         # hold Ctrl+Space, speak, release
python -m veda voice --file clip.wav         # one turn from an audio file
```
- Speak English, Telugu or Hindi; VEDA answers in the same language (Telugu/Hindi go through NLLB to English
  and back). Approvals work by voice too: "yes, do it", "undo that".
- Pressing the hotkey again, or saying "stop", interrupts speech. If audio is unclear VEDA says
  "Didn't catch that, say again or type it." and offers a typed prompt (Telugu script is fine).
- Pipeline: light numpy denoise -> Silero VAD -> faster-whisper (`base` detects the language and handles
  English; `telugu-small-ct2` and `small` handle Telugu and Hindi) -> assistant -> Piper TTS.
- Latency on this laptop (speech end -> first spoken word, warm): English ~2.4 s, Telugu ~6.2 s
  (~5.4 s with `voice.language: te`, which skips language detection). Models unload after 5 idle minutes.
- Models live in `models/` (gitignored); `python -m veda doctor` reports whether they are present.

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
cd ui; npm test
```
Tests never touch the real Ollama, microphone, Recycle Bin or user folders; they use fakes and temp dirs.

## Layout
```
veda/          package: config, log, doctor, main, hud, db/, safety/, tools/, agent/, api/, voice/
ui/            React + Tailwind HUD (src/), Tauri tray shell (src-tauri/)
scripts/       voice model setup
tests/         pytest suite
veda.yaml      configuration
.aidlc/        AIDLC workflow kit (spec in .aidlc/context/spec.md)
```
