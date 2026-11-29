# S1 - Web chat (P1 Owner, F5)

Purpose: a local page at `http://127.0.0.1:8765/` to chat with VEDA and approve or undo cleanups.
This is a temporary Phase 1 UI; the React HUD replaces it in Phase 3.

## Layout
- Header: "VEDA", status dot (green = server reachable, red = unreachable), Undo button on the right.
- Message list (scrolls): user messages right-aligned, VEDA replies left-aligned, monospace for lists.
- Approval card (inside the VEDA reply when a proposal exists): count, total size, first paths,
  buttons **Approve** and **Reject**. When a second confirmation is needed the Approve button becomes
  **Confirm again**. After a decision the buttons are disabled.
- Input row: text box (Enter sends) and Send button.

## States
- Empty: hint text with example commands.
- Loading: Send disabled and a "thinking..." bubble while waiting.
- Error: red bubble "Can't reach VEDA. Is `python -m veda serve` running?" and status dot red.

## Actions
- Send -> `POST /chat {message, session_id}`.
- Approve -> `POST /proposals/{id}/approve {session_id, second_confirm}`; Reject -> `POST /proposals/{id}/reject`.
- Undo -> `POST /undo`.

## Style
Flat, dark/light via `prefers-color-scheme`, teal accent (VEDA.md section 9), no heavy glow.
