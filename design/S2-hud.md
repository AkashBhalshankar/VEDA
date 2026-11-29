# Phase 3 screens: HUD (S1), Boot (S2), Orb (S3)

Served by the backend at `http://127.0.0.1:8765/hud/` (hash routes), shown in Tauri windows or any browser.
Style (VEDA.md section 9): flat, clean, smooth micro animations, dark and light themes, no heavy glow.
Ring colors: CPU teal `#14b8a6`, RAM amber `#f59e0b`, disk coral `#f87171`.

## S1 - HUD dashboard (`#/`)
- **Header**: "VEDA" wordmark, health score badge (0-100; green >= 80, amber >= 60, red below), listening chip
  ("Hold Ctrl+Space to talk" / "Listening..." / "Thinking..." / "Speaking..." / "Voice off"), theme toggle.
- **Rings row**: three animated SVG rings with % in the middle and label below (CPU, RAM, Disk C:);
  sub-label shows battery and uptime.
- **Alerts card**: list of alerts (title, detail, level stripe) with action buttons ("Clean 12 GB" style labels
  come from the backend: "Clean junk", "Review first", "Show top apps"). Empty state: "All good. No alerts."
- **Briefing card**: greeting + 3-4 short lines from `/briefing`; refresh every 5 minutes.
- **Chat panel**: messages (user right, VEDA left, monospace for lists), approval card on proposals
  (count, size, first paths, Approve / Reject; becomes Confirm again when needed), Undo button, input box.
  Voice turns from the push-to-talk loop also appear here (with the language tag).
- **States**: connecting (rings at 0 with "Connecting..."), live, disconnected banner "Backend offline -
  retrying" (auto-reconnect every 3 s).

## S2 - Boot (`#/boot`)
- Centered animated ring (rotating arc), "Initializing Veda..." then each check row appears with ok / warn / fail
  icon (Backend, Ollama, Microphone, Disk, Internet, Voice).
- When done: show the greeting ("Good evening, Akash, all systems online"), ask the backend to speak it,
  fade out after ~1.5 s and navigate to the HUD.
- Backend down: "Waiting for VEDA backend..." and retry every 2 s.

## S3 - Orb (`#/orb`)
- 72 px circle on a transparent window; color/pulse by voice state: idle teal (slow breathe), listening coral
  (fast pulse), thinking amber (spinning arc), speaking teal (ripple), offline grey.
- Click: open the HUD window (Tauri command `show_main`; in a browser it opens `#/`).
