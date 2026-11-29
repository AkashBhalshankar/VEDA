# bench/
Benchmark ideas for regression-testing prompts/skills/policies. Run `python .aidlc/aidlc.py bench` (real model) or `bench --dry-run` (control-flow only).
Each run is stored in `results.jsonl` with the prompt digest; the next run compares against the previous one and flags status regressions, token blow-ups (+30%) and extra heals.
Add your own `ideas/*.md` (keep them small and deterministic).
