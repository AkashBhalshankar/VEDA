# Spec: VEDA Phase 7 - Dev mode

## Goal
Work on your code by voice or chat: remember projects, snapshot and restore your work, run tests, commit and push
(with approval), explain errors, draft READMEs and standups, manage local models. Plan source: `VEDA.md` 6.6.

## Personas
- P1 - Owner (an AI engineer): "run the tests", "make a checkpoint", "commit my changes", "explain this error".

## Constraints
- Anything that changes files, history or settings goes through propose -> approve -> apply -> undo (Safety tasks).
- A push needs two confirmations and never forces. Secret-looking files are never committed.
- Checkpoints never touch branches, the staging area or the working tree (hidden refs only).
- Tests run only with known programs and no shell. Only registered projects are touched.
- The rule router handles every command; dev tools are hidden from the language model to keep its tool list short.

## F1 - Project memory
- Acceptance: register projects (stack detected), switch the active one (optionally open in VS Code), remember notes
  and decisions per project, show project info.
## F2 - Git safety net
- Acceptance: status; checkpoint of the whole working tree (including untracked files); restore as a dry run first
  with an automatic pre-restore checkpoint and undo; commit (dry run, undo) and push (two confirmations).
## F3 - Tests and errors
- Acceptance: run the project's tests and summarize; explain an error from the last failed run, the clipboard or
  pasted text, instantly for common errors and with the local model otherwise.
## F4 - Docs, models, assistant bridge
- Acceptance: standup from git history, README draft (never overwrites), list/benchmark/switch/pull Ollama models,
  optional bridge to a coding assistant (off by default, checkpoint first, undo).
