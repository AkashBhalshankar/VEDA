# Spec: VEDA Phase 6 - Productivity pack

## Goal
Everyday helpers you can use by typing or talking, all local and offline: reminders and timers, notes, to-dos,
a focus (Pomodoro) timer, then expenses, journal, job tracker, clipboard history, vault, converters and a download
organizer. Plan source: `VEDA.md` Phase 6. Built in three slices (A, B, C), each tested and pushed.

## Personas
- P1 - Owner: says "remind me at 5 to call the bank", "add milk to my to-do list", "start a pomodoro".

## Constraints
- Local SQLite only (tables from the Phase 0 schema; schema v2 adds `reminders.repeat` and `focus_sessions`).
- Anything that moves or deletes files goes through the Phase 1 safety layer (propose, approve, undo).
- Handled by the rule router first (instant, no LLM); the LLM only sees the tools as a fallback.
- Reminders fire only while the VEDA server is running; they show on the HUD and are spoken in character.

## Slice A
### F1 - Understanding times
- Acceptance: "in 10 minutes", "at 5 pm", "tomorrow at 9", "on Friday", "next Monday", "on 5th December", "tonight",
  "every day / weekday / Monday at 8" are understood; a bare "at 5" means the next 5 o'clock; missing times default
  to 9 AM and say so; past times are refused.
### F2 - Reminders, notes, to-dos
- Acceptance: add / list / cancel (by number or words) / snooze reminders; repeating reminders move to their next
  time and never pile up after downtime; notes with #tags and search; to-dos with optional due dates, finish by
  number or words, ambiguity asks which one.
### F3 - Focus timer
- Acceptance: work/break cycles with a spoken nudge at each switch; sessions are logged to `focus_sessions`.
### F4 - Delivery and interfaces
- Acceptance: a scheduler in the server delivers due reminders and focus messages to the HUD (banner with Snooze /
  Dismiss) and by voice; the briefing card shows today's reminders and open to-dos; router rules and tools for all of it.

## Slice B: expenses, journal, preparation tracker (owner replaced the job tracker), start with Windows
## Slice C: clipboard history, encrypted vault (terminal), converters + calculator, download organizer (safe move), screen OCR
