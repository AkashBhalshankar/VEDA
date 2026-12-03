# Changelog

## Study history (2026-12-03)
- Study screen: **Catch up** lists every undone task from earlier days (tick it, or open its day); **All days** grid
  shows each day done / partly / missed, click to open any day (past or coming up) and tick tasks there;
  **Mark whole day done** / **Reset day**. Voice: "what did I miss".

## Clearer hearing (2026-11-30)
- Measured on your real recordings: short commands are now decoded with a wider search (beam 5, about 0.2 s slower)
  and the command-word hint is used on short clips only (on long speech it made Whisper repeat "what's the weather").
- Spectral denoise is off by default: on quiet-mic clips it turned "What did I say?" into "Over to you".
- `voice.mic_level` sets the Windows microphone volume at start (yours was 80%, now 100%).

## Study coach, dictation, screen and clipboard helpers (2026-11-30)
- **Good morning:** "good morning" gives the weather, today's study plan and your briefing in one go.
- **Study coach:** "quiz me on binary search" (or just "quiz me": today's topic, or your weakest one) asks a question;
  say "my answer is ..." to have it graded kindly, "I give up" for the answer, "next question", "quiz score" for what to
  revise. Scores stay on this PC (data/study_quiz.json).
- **Dictation:** "start dictation" types everything you say into the window that has focus (no wake word needed);
  "new line" / "new paragraph" work; "stop dictation" ends it. Nothing said while dictating is treated as a command.
- **Explain my screen:** reads the screen with OCR and explains it, errors included.
- **Clipboard helper:** "summarize / translate to Hindi / fix the grammar of / explain what I copied"; fixes and
  translations are put back on the clipboard.
- Speech: the wake check uses the light model and the command is heard again with the accurate one; more example
  phrases bias recognition; every mute is logged with its cause.

## One floating companion (2026-11-30)
- VEDA is now a single draggable, always-on-top **robot orb** (a round robot face; or an "aurora" sphere, switch with
  the Look button), a compact round orb of 60 px (in a transparent 104 px window, so its glow is never clipped square). Nothing else is on screen. It remembers where you leave it.
- When you talk to it (or click it, or use the tray) a **response panel** opens beside the orb, writes the answer
  out, and shows **cards that fit the answer**: weather, web results with Open buttons, biggest files, system gauges,
  your study plan (tick tasks, Start studying), conversation recall, approvals (Approve / Reject), voice choices.
  Follow-up chips ("Clean junk", "Weather tomorrow") are sent as if you said them. It closes itself when quiet.
- The old dashboard (seven screens) is still there: tray menu "Open dashboard" or the Dashboard button in the panel.
- **Natural voice:** Kokoro-82M (free, offline, runs on CPU: about 2.8 s to make 5.4 s of speech on this laptop) is the
  default female voice (Heart); Piper stays as the fast fallback and for Hindi and Telugu. Speech is generated in
  the background one sentence ahead of what is playing. Nine Kokoro voices (Heart, Bella, Nicole, Sarah, Emma,
  Isabella, Adam, Michael, George) plus five Piper ones; "use a female voice", "use the emma voice".
- **Websites:** "open YouTube", "search YouTube for lo-fi", "directions to the airport", GitHub, Gmail, Wikipedia,
  Amazon and about 25 more, opened in your browser (fixed list, never arbitrary links). **Weather** by voice
  ("weather in Hyderabad", "will it rain tomorrow") from wttr.in with a weather card.

## New HUD (2026-11-30)
- A new look: dark, angular "Stark HUD" panels with cut corners, linear segmented gauges and line graphs. No round
  orb, no rings and no green. Three accent colours, switchable (Arc blue, Stark gold, Violet) and remembered.
- Seven screens instead of one: **Home** (clock, briefing, vitals, next reminders and to-dos, alerts), **System**
  (CPU / RAM / disk with live graphs, health, temperatures, heaviest programs, junk / Defender / update lines),
  **My day** (focus timer, reminders, to-dos, notes, money, preparation progress), **Dev** (projects, git state,
  commits, checkpoints, models), **Files** (research and weekly reports, file index, running research),
  **Activity** (everything VEDA changed, with undo) and **Control** (microphone, friend / Jarvis, modes, routines,
  colour, Telegram, plugins). Keys 1-7 switch; screens refresh by themselves.
- No chat box, like JARVIS: you talk, and the HUD answers with screens. Say "show me the system screen" (or system,
  my day, dev, files, activity, control, home); it also switches by itself to the screen an answer is about (ask
  about your reminders and it shows My day). `hud.auto_screen: false` turns that off. Your last answer shows as a
  short-lived card. A hidden command line (press `/` or Ctrl+K) is there for when the microphone is muted.
- Approvals appear as a card on every screen with the exact dry run: Approve / Reject by click, or just say yes.
- The floating round orb is now a slim bar widget with a voice meter (equalizer) and a short state word; the boot
  screen and the loading page use the same look.
- New read-only endpoints for the screens: `/panel/<name>` and `/pending`.

## Streaming speech (2026-11-30)
- In conversation VEDA now speaks each finished sentence while the model is still writing the next one, instead of
  waiting for the whole reply. Measured with your models: first spoken reply after 1.8-3.5 s instead of 3-10 s.
  The "Hmm, give me a second" filler is only used on the slow path (tools / Code Mode), where nothing can stream yet.
- Never mid-sentence: only whole sentences are spoken; if the model runs out of room, the dangling half sentence is
  dropped (also from the written reply). Abbreviations ("Dr.") and numbers ("3.5 GB") do not split sentences.
- Only for English replies; Telugu and Hindi are translated as one piece. Reading stops after about twice
  `voice.max_spoken_chars`. Turn off with `voice.stream_speech: false`.

## Code Mode (2026-11-30)
- Optional (`agent.code_mode: true` in veda.yaml, default off): for multi-step PC requests the language model writes a
  few lines of Python against a compact typed API of VEDA's tools instead of calling tools one at a time. Several
  steps then cost one model round trip. Inspired by Cloudflare's "Code Mode". Measured here with the 7B model on
  three multi-step requests: 15-25 s versus 38-42 s with tool calls (when the model is already loaded).
- The code runs in a locked-down interpreter: only the offered tool functions and a few harmless builtins; no
  imports, `def`/`class`, `while`, `lambda`, `try`, attribute names starting with `_`, `.format`; at most 12 tool
  calls, 1,000-item ranges and a time limit. Risky tools still only create proposals that need your yes. If the code
  fails twice VEDA falls back to ordinary tool calls.
- Known limits: a 7B model sometimes picks the wrong functions or drops details; ordinary tool calling is a little
  steadier. Single-step requests never reach it (the rule router answers those instantly).

## Faster answers (2026-11-30)
- Cause found: every question to the language model carried 51 tool descriptions (3,500 tokens); on this CPU that
  took 70-140 s to read before the model saw your words. Now only the few tools that match what you said are sent
  (none for plain conversation), so the prompt is about 10x smaller.
- Plain conversation (jokes follow-ups, advice, small talk) uses a small fast model (`ollama.chat_model:
  qwen2.5:3b`) with a 120-token reply cap; tools and research still use the 7B brain model. Measured: 4-7 s per
  chat reply instead of 10-150 s. Both models are pre-loaded when VEDA starts and stay loaded for 30 minutes.
- "Is my laptop slow / sluggish / lagging" now runs the real process check instantly instead of asking the model.

## VEDA as a friend (2026-11-30)
- New **buddy** style (say "talk to me like a friend"; "be formal" or "Jarvis mode" switches back; the choice is
  remembered): casual, quick-witted and quietly wise. It uses your name instead of "sir", answers open conversation
  with a warmer, more varied model setting, listens first and gives one practical piece of advice, and switches off
  the jokes if you sound really down (and points to someone you trust or a helpline).
- "Tell me a joke" / "cheer me up" (29 jokes, tech, student and general), "give me some wisdom" (24 sayings, quotes
  named only when the source is certain), "motivate me" (10 pep talks). Instant and offline; nothing repeats until
  the list is used up.
- The brain model now stays loaded for 30 minutes (`ollama.keep_alive`): the first question after a quiet spell no
  longer waits minutes for a reload.

## Phase 8 - Automation and polish (2026-11-30)
- Scheduled routines (run inside VEDA, missed ones catch up when it starts within a grace window): **morning
  briefing** (08:00: health score, alerts, new downloads, reminders, to-dos, study progress; optional top news),
  **nightly cleanup check** (22:30: only *suggests* "say 'clean junk'", never deletes) and **weekly report**
  (Sunday 18:00: spending, study hours, focus sessions, to-dos, PC health, disk, commits; saved in `reports/`).
  "give me the briefing", "weekly report", "scheduled routines", "turn off the nightly cleanup", "set the morning
  briefing at 7:30" (kept in the database, `veda.yaml` is not rewritten).
- Windows security: "is defender on" (real-time protection, definitions age, last scan), "run a defender scan"
  (needs your yes, runs Defender's own quick scan in the background), "check for windows updates".
- Mode profiles (`modes:` in veda.yaml): coding, study, night, job-search, gaming. "switch to study mode" opens
  your apps / links, starts a focus block, mutes the microphone; modes that close programs ask first. "exit mode".
- Macro recorder: "teach you a routine called morning setup", do the steps, "stop recording", then "run the morning
  setup routine". A macro is only the things you said; replay goes through the normal assistant, so every safety
  approval still applies and replay pauses at the first one.
- Plugins: drop a `.py` file in `plugins/` (see `plugins/README.md`) with a tool schema and optional trigger
  phrases; broken plugins are skipped with a reason ("list plugins").
- Telegram bot (free, off by default): create a bot with @BotFather, set `telegram.enabled/token/chat_id`. Only your
  chat is answered, "yes"/"undo" from the phone are refused unless `telegram.allow_actions` is true, notices and
  reminders are forwarded to the phone. The token is never logged.
- Not built (marked optional/later in the plan): voice-ID, face unlock, time tracker / app analytics, automatic
  wallpaper by time of day.

## Phase 5 - Web and research mode (2026-11-30)
- "Search the web for ...", "google ...", "latest news on ..." give the top results with links. "Summarize <link>"
  reads one page and gives a few cited bullet points.
- "Research <topic>" and "startup ideas for/in <area>" run a background job: 6-7 sub-questions, a web search for each,
  up to 14 real pages read (one per site), then a markdown report in `reports/` with Key takeaways, one section per
  question, an idea shortlist (startup mode), **Gaps and cautions** and numbered **Sources**. "Research status",
  "stop the research" and "show my reports" work any time; VEDA tells you when the report is saved.
- Honesty checks: the local model only sees numbered excerpts of fetched pages; a bullet without a real source
  number is dropped, and a number that the cited page does not contain is marked "figure not found in the cited
  page". The report also flags thin evidence (single source), pages that could not be read, fewer than 8 different
  sites, and a missing language model (then it quotes the pages).
- Search backends (`web.backend: auto`): your own SearXNG (`web.searxng_url`), Brave (free key), then DuckDuckGo
  (no key). **No Docker is needed**: DuckDuckGo works out of the box (plan deviation: the plan's Docker SearXNG is
  optional because Docker is not installed and C: is nearly full). Page text is cleaned with trafilatura; PDFs are
  read too. JavaScript-only pages are reported as unreadable (no Playwright, to keep the install small).
- Free search is more reliable: if DuckDuckGo finds nothing, the same keyless library tries Google, Yandex, Bing,
  Yahoo, Mojeek and Brave in turn (`web.free_engines`). No account, key or payment is ever needed.
- Safety: only public http(s) pages are fetched (localhost, LAN addresses and cloud-metadata addresses are refused,
  also after redirects); size and time limits; web text is treated as data, never as instructions.
  `web.enabled: false` keeps VEDA fully offline. Search words are sent to the search engine.

## Phase 7 - Dev mode (2026-11-30)
- Projects: "add project D:\code\myapp" (stack detected: Python, Node, Java, Rust, Go, .NET and common libraries),
  "switch to project X" / "open X in VS Code", "remember that X uses SQLite", "what do you know about X".
- Git safety net: "make a checkpoint" snapshots everything (untracked files too) in a hidden ref, without touching
  your branches, staging area or files. "Restore the checkpoint" shows a dry run, makes a safety checkpoint of the
  current state, restores, and "undo that" reverses it (files created since are never deleted).
- "Commit my changes" (dry run, `.env`/keys/password files are always left out, "undo that" un-commits) and "push
  my changes" (needs two yeses, never forces).
- "Run the tests" (auto-detected: pytest, npm, Maven, Cargo, Go, .NET; or `dev.test_cmd` in veda.yaml) with a
  one-line summary and the failing tests; "explain this error" uses the last failed run, the clipboard or pasted
  text: instant fixes for ~25 common errors, the local model for the rest.
- "Standup" / "what did I do yesterday" from git history; "generate a README" writes `README.draft.md` (never
  overwrites yours).
- Model manager: "list my models", "benchmark my models" (tokens/s on this laptop), "switch to model X" (edits
  `ollama.brain_model`, keeps a `.bak`, undoable), "pull model X" (checks free disk, downloads in the background and
  tells you when done).
- Optional bridge to a coding assistant (`dev.assistant.enabled: true`, default off): "ask claude to ..." runs your
  configured command in the project after a checkpoint, with two confirmations and undo. The request text is sent
  to that tool.
- Safety layer: new reviewed `task` action type (commit, push, restore, model switch/pull, assistant) with the same
  propose / approve / undo flow as deletions. Dev tools are hidden from the language model's tool list.
- HUD banner also shows VEDA notices (e.g. a finished model download). Fixed: a project inside another repository
  (such as the home folder's accidental `.git`) is not treated as a repo of its own.

## Phase 6, slice C - Clipboard, vault, converters, download organizer, screen text (2026-11-30)
- Clipboard history: "what did I copy", "find the wifi code in my clipboard", "copy item 2 again", "clear my
  clipboard history". Text only, kept locally for 7 days (200 items). Password-manager copies and password / API-key
  looking text are never recorded (`clipboard.skip_secrets`); `clipboard.enabled: false` stops recording.
- Converters and calculator, no LLM: "convert 5 km to miles", "what is 20 celsius in fahrenheit", "how many MB in
  2 GB", "what is 15 percent of 2400", "12 * (3 + 4)", "square root of 81". Arithmetic only (no code is evaluated).
- Download organizer: "organize my downloads" shows a dry run (which file goes to Documents, Images, Videos, Music,
  Archives, Installers, Code), moves only after "yes, do it", never overwrites or deletes, skips files newer than
  2 hours, partial downloads and Office lock files, and "undo that" puts everything back (new safe `move` action).
- Screen text: "read my screen", "what's on my screen", "copy the text from my screen" (local OCR; the screenshot is
  never saved; the first read takes ~12 s on this CPU).
- Encrypted vault, terminal only: `python -m veda vault init | add | get | list | delete | passwd`. scrypt + Fernet
  encryption, passphrase typed hidden and never stored, `get` copies the secret to the clipboard and clears it after
  20 s. Asking VEDA to save a password in chat or by voice explains this instead: secrets are never spoken or logged.
- New dependency: cryptography. Database schema v4 (automatic upgrade): `clipboard`.
- Not built: screen recorder (needs heavy video tooling), voice-driven vault, currency conversion (needs internet).

## Phase 6, slice B - Expenses, journal, preparation tracker; start with Windows (2026-11-30)
- Start with Windows: `python -m veda autostart on` puts a small launcher in your Startup folder; VEDA starts 15 s
  after you log in (tray, orb, boot greeting). `autostart off` removes it, `autostart status` shows it.
- Preparation tracker (instead of the job tracker, by request): goals with an optional date ("start preparing for
  the GATE exam by 15 March"), topics ("add topics transformers, RAG and agents to GATE"), study time ("I studied
  transformers for 45 minutes", "log 2 hours on system design"), progress ("mark transformers as learned", "I
  revised transformers"), "how is my preparation going" (percent, days left, hours this week, study streak) and
  "what should I study next". The briefing card shows each goal's progress and your streak.
- Expenses ("spent 200 on lunch", "I paid 1,200 for rent yesterday") with automatic categories, "how much did I
  spend this month / on food", "show my expenses", "delete expense 3". Amounts are spoken as rupees.
- Journal ("journal: today was productive", "dear diary ...", "read my journal", "what did I write yesterday").
- "Mark X as done" also works for preparation topics when no to-do matches.
- Database schema v3 (automatic upgrade): `journal`, `prep_goals`, `prep_topics`, `prep_log`.

## Phase 6, slice A - Reminders, notes, to-dos, focus timer (2026-11-30)
- "Remind me at 5 pm to call the bank", "in 20 minutes", "tomorrow at 9", "every Monday at 8", "set a timer for
  10 minutes", "wake me up at 7". Plain-English times (`veda/productivity/timeparse.py`); a bare "at 5" means
  the next 5 o'clock; a date without a time means 9 AM (and VEDA says so); past times are refused.
- Reminders fire from a scheduler inside the server: HUD banner with Snooze 10 min / Dismiss, and spoken in
  character ("Excuse me, sir. A reminder: ..."). Repeating reminders (daily, weekdays, weekly, monthly) move on,
  and a laptop that was off for days gets one late reminder, not a pile. "Snooze for 15 minutes" works by voice.
- Notes ("take a note: ...", "show notes about wifi", #tags), to-dos ("add buy milk to my to-do list", due dates
  like "by Friday", "mark buy milk as done", asks which one when several match), Pomodoro / focus timer ("start a
  pomodoro", "start a 50 minute focus session", "how much time is left") with a nudge at each work/break switch.
- The briefing card now mentions today's reminders and open to-dos.
- Database schema v2 (automatic upgrade): `reminders.repeat`, `focus_sessions`.
- Reminders only fire while VEDA is running (start it with the tray app or `veda serve`).

## Phase 4 - File intelligence (2026-11-30)
- Ask in plain words: "find the invoice from March", "where is my resume", "search my files for the loan
  agreement". Answers come from a local, read-only index; typed or spoken, no LLM needed.
- Index (`veda/rag/`): text/markdown/code/csv/json/html, PDF (pypdf), Word (python-docx) and images (RapidOCR);
  incremental (unchanged files are skipped, edits re-indexed, deleted files removed), runs in the background.
  Never reads secrets (.env, keys, certificates, password files), hidden/build/system folders or VEDA's own data.
- Hybrid search: keywords (SQLite FTS5 / BM25) + embeddings (`nomic-embed-text` via Ollama) + file names, with
  hints from the question: month, year, "last week", "yesterday", "pdf", "photo". Keyword search keeps working
  when Ollama is down; vectors are filled in on the next run.
- Commands: `python -m veda index [folder] [--force]`, `python -m veda find <words>`; tools `search_files`,
  `index_files`, `index_status`; `veda doctor` checks the embedding model.
- Decision vs plan (ChromaDB): embeddings are stored in SQLite (float32 blobs + numpy cosine) next to the FTS5
  index: no new heavy dependency, atomic incremental updates, and it fits one file (`data/rag.db`).
- Calibrated on the real model: related texts score 0.6-0.8, unrelated 0.4-0.55, so `rag.min_similarity: 0.55`.
- New dependencies: pypdf, python-docx, rapidocr-onnxruntime (optional: without it images are found by name).

## Phase 3.5 - Hands-free voice, JARVIS persona, mute (2026-11-30)
- Wake words ("Hey Veda", "Rey Veda", "Hey", "Rey"): always-listening loop with Silero VAD, a chime when it
  wakes, a 30 s follow-up window without the wake word, and "Hey Veda, keep listening" for free conversation
  until "go to sleep". The HUD header shows what VEDA heard, so speech is never silently ignored.
- Small talk (greeting, thanks, feelings, bye) answers instantly; the LLM gets recent history.
- JARVIS persona (`persona: jarvis|friendly`, `address: sir`): formal, dry wording, British male Piper voice
  (en_GB-alan), slower and steadier speech with pauses between sentences; "Certainly, sir." before tool answers.
- Replies are spoken as whole sentences (up to `max_spoken_chars: 300`), never cut mid-sentence; VEDA ignores
  the mic while speaking; Ctrl+Space is the only way to cut it off (`hotkey_stops_speech`).
- Mute: HUD button, Ctrl+Alt+M, tray menu, or "mute yourself". Muted = audio is discarded, nothing is heard.
- `voice.debug_clips: N` keeps the last N raw clips for mic tuning (off by default).

## Phase 3 - HUD and boot screen (2026-11-30)
- React + Tailwind HUD served by the backend at `/hud/`: live CPU/RAM/disk rings over WebSocket (2 s),
  health score with reasons, proactive alerts with action buttons, briefing card, chat with approval cards,
  Undo, voice listening chip, dark/light theme, responsive down to phone width.
- Backend: `/ws` (metrics + voice events, local origins only), `/alerts/action` (whitelisted commands ->
  dry-run proposal), `/briefing`, `/status` (boot checks), `/metrics`, `/speak`, health history every minute.
- `veda serve --voice` runs push-to-talk inside the server and streams voice state and turns to the HUD.
- Boot screen (checks, spoken greeting, fade to HUD) and floating orb (voice state, click to open HUD).
- Tray app (Electron, `ui/electron`): tray icon + menu (Open HUD, Show / hide orb, Quit), HUD and orb windows,
  starts the backend if needed and stops it on Quit, hides to tray on close; sandboxed renderers, navigation
  locked to the local backend, strict CSP; `scripts/VEDA.vbs` launcher.
- Decision (VEDA.md 5/14.10): Electron instead of Tauri because the Windows SDK (needed by Rust's MSVC target)
  is not installed and would need ~3 GB on the nearly full C:. The Tauri shell (`ui/src-tauri`) is kept and
  compiled in CI so it can replace Electron later.
- Toolchains installed on D: only: Rust in `D:\AIEngineer\.toolchains` (PATH unchanged), npm cache there too.
- Fixed: greeting said "afternoon" after midnight; HUD layout at narrow widths.

## Phase 2 - Voice (2026-11-29)
- `python -m veda voice`: push-to-talk (Ctrl+Space), spoken replies, interrupt by key or "stop", typed fallback
  when audio is unclear; `--file` for a single clip, `--no-speak`.
- English, Telugu and Hindi: faster-whisper `base` detects the language and transcribes English; Telugu uses a
  Telugu-tuned Whisper small (converted to CTranslate2 int8), Hindi uses Whisper small; NLLB-600M translates
  to and from English; Piper voices speak all three languages offline.
- Replies are streamed clause by clause so speech starts while the rest is translated/synthesized.
- Lazy model loading with idle unload; `doctor` reports voice models; `scripts/` to download/convert models.
- Router: accepts "disc" and more "how ... my computer" phrasings (found with real Whisper output).
- Decisions (VEDA.md 14.10): numpy spectral-gating denoise instead of DeepFilterNet (needs PyTorch ~1 GB);
  Piper Telugu voice instead of MMS/edge-tts (offline); push-to-talk instead of a wake word for now;
  Whisper large-v3/turbo rejected (~25 s per utterance on this CPU).
- Reused existing local models (NLLB, converter environment) instead of re-downloading.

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
