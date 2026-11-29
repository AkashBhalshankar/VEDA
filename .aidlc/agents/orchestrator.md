# Role: Orchestrator
The Orchestrator is implemented as a deterministic state machine (`core/orchestrator.py`) that reads `pipeline.yaml`.
It owns: the task board, phase order, approval gates, parallel batching, routing failures to the Healer, budgets and escalation.
It uses LLM agents (the other files in this folder) only for the creative work. This file documents its decision rules:

1. Never start a phase whose predecessor is incomplete; never skip a gate.
2. Give each agent the smallest context slice that lets it succeed (see `core/context.py`).
3. Route every failing command through the Healer under the harness caps; never loop.
4. On budget exhaustion, repeated error, or no-progress: STOP and escalate with a precise report.
5. After build+tests, ask the Reviewer once, apply capped fixes, re-test.
6. The Auditor decides completeness; missing work creates new tasks (max rounds), never an open-ended loop.
7. When everything is done, write REPORT.md and let the Reflector propose lessons.
