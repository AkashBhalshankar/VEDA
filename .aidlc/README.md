# .aidlc - drop-in software-factory kit
Copy this folder into any project. Then ONE command:

    python .aidlc/aidlc.py go @dropsync.md

Requires Python 3.10+, `pip install anthropic pyyaml`, `ANTHROPIC_API_KEY` (or `--dry-run`). Check with `python .aidlc/aidlc.py doctor`.
Everything is plain files: `pipeline.yaml` (phases), `harness.yaml` (limits), `policies.yaml` (quality rules), `agents/*.md` + `skills/*.md` (prompts),
`blueprints/` (golden paths). Full docs: `docs/` in the kit repo (start with 01-overview.md and 11-software-factory.md).
