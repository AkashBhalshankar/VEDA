# learn/
`lessons.json` (machine) and `lessons.md` (human) hold lessons distilled from heals and your corrections.
New lessons are `pending` until you run `python .aidlc/aidlc.py learn --approve all` (or specific ids).
Only approved lessons are injected into agent context (top-k by relevance, capped) so learning never bloats tokens.
