# Spec: VEDA Phase 3 - HUD and boot screen

## Goal
A JARVIS-style HUD: live CPU/RAM/disk rings, health score, proactive alerts with action buttons, a briefing card,
chat with approval cards, a floating always-on-top orb, a tray app and a boot sequence. Plan source: `VEDA.md`
sections 6.3 (alerts, health score), 9 (UI/UX), 12 (Phase 3).

## Personas
- P1 - Owner: glances at the HUD to see PC health, acts on alerts with one click, chats or talks to VEDA, and
  keeps it running from the system tray.

## Stack
- Backend: existing FastAPI (127.0.0.1:8765) + WebSocket `/ws`; HUD served at `/hud/` from `ui/dist`.
- Frontend: React + Tailwind (Vite), hash routes `#/` (HUD), `#/boot`, `#/orb`; vitest for component tests.
- Shell: Tauri 2 (Rust): tray icon + menu, HUD window and orb window that load the local backend URL, starts
  `python -m veda serve --voice` when the backend is not running, hides to tray on close.

## Constraints
- Rings: CPU teal, RAM amber, disk coral (VEDA.md section 9); flat style, dark and light themes, no heavy glow.
- Live updates every `hud.interval_sec` (default 2 s) over WebSocket; temperatures sampled less often (slow on Windows).
- Alert actions never delete directly: they run a command through the assistant, which returns a dry-run proposal.
- WebSocket accepts only local origins; POSTs keep the `X-VEDA` header and Host checks from Phase 1.

## Feature: F1 - Health score, alerts and briefing (backend)
- Personas: P1
- Acceptance: health score 0-100 from CPU, RAM, disk, temperature and battery, with the reasons that lowered it.
- Acceptance: alerts for disk > `alerts.disk_percent`, RAM > `alerts.ram_percent`, CPU > `alerts.cpu_percent`,
  temperature > `alerts.temp_c`, battery < `alerts.battery_percent` (unplugged); each alert has action buttons.
- Acceptance: `POST /alerts/action` runs an alert's command (e.g. "clean junk") and returns the reply with its proposal.
- Acceptance: `GET /briefing` returns a greeting, health score, alert count, new Downloads (24 h) and uptime.
- Acceptance: `GET /status` gives boot checks (backend, Ollama, mic, disk, internet, voice models); health history is
  stored in SQLite every `hud.history_sec`.

## Feature: F2 - Live updates and voice state
- Personas: P1
- Acceptance: `/ws` sends a metrics message (cpu, ram, disks, battery, score, alerts) every interval.
- Acceptance: `serve --voice` runs push-to-talk in the server and broadcasts voice state
  (idle / listening / thinking / speaking) and voice turns to the HUD; `POST /speak` speaks a short text.

## Feature: F3 - HUD frontend
- Personas: P1
- Acceptance: rings update live from `/ws`; alerts card buttons trigger proposals that appear as approval cards;
  briefing card; chat panel with Approve / Reject / Confirm again / Undo; listening chip; theme toggle;
  disconnected state when the backend is down.

## Feature: F4 - Boot screen, orb and tray app
- Personas: P1
- Acceptance: boot screen shows an animated ring, "Initializing Veda...", runs the status checks, speaks a greeting
  ("Good evening, Akash, all systems online") and fades into the HUD.
- Acceptance: orb is a small always-on-top window showing voice state; clicking it opens the HUD.
- Acceptance: the tray app starts the backend if needed, has Open HUD / Show-Hide orb / Quit, and hides the HUD
  to the tray on close.

## Screen: S1 - HUD dashboard (persona P1, feature F3)
- Rings, health score, alerts with actions, briefing, chat with approvals, listening chip; states: connecting,
  live, disconnected, no alerts.

## Screen: S2 - Boot screen (persona P1, feature F4)
- Animated ring, checks list with ok/warn/fail, greeting, fade to HUD; states: checking, done, backend down.

## Screen: S3 - Orb (persona P1, feature F4)
- Circle with state color/pulse (idle, listening, thinking, speaking, offline); click opens the HUD.

## Out of scope
- Launch with Windows (autostart), Pomodoro blocks/calendar/news in the briefing (later phases), wake word.
