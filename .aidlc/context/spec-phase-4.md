# Spec: VEDA Phase 4 - File intelligence (RAG)

## Goal
Find files by meaning, not just by name: "find the invoice from March", "where is my resume", "search my notes
for the loan agreement". An incremental, local, read-only index of documents, PDFs, text and images (OCR) with
hybrid search (keywords + embeddings + file name + date hints). Plan source: `VEDA.md` 6.2 and Phase 4.

## Personas
- P1 - Owner: asks in plain words (typed or spoken) and gets the right file in the top 3, with its folder.

## Stack
- Embeddings: `nomic-embed-text` through the local Ollama (models live on D:). Vectors are stored in SQLite
  (float32 blobs, numpy cosine) with FTS5 for keywords - one file (`data/rag.db`), no extra service.
  Decision vs plan (ChromaDB): same behavior at laptop scale, zero new heavy dependency, atomic with the
  incremental bookkeeping, and the search keeps working (keywords only) when Ollama is down.
- Text extraction: plain text/code/markdown/csv/json, PDF (pypdf), Word (python-docx), images (RapidOCR, optional).

## Constraints
- Read-only: indexing never changes, moves or deletes a file; the index is the only thing written.
- Only the configured roots (default Documents, Desktop, Downloads). Never AppData, Program Files, Windows,
  .git/node_modules/venv folders, hidden folders, or secret-looking files (.env, keys, certificates, password
  stores). Size caps per file; symlinks/junctions not followed.
- Incremental: unchanged files (same mtime and size) are skipped; deleted files leave the index; a failing file
  never stops the run. Embedding failures degrade to keyword search and are retried on the next run.
- Indexing runs in the background (one run at a time) and can be asked for status; search works while it runs.
- Everything local; nothing is sent anywhere except to the local Ollama.

## Feature: F1 - Extraction and chunking
- Personas: P1
- Acceptance: text, markdown, code, csv, json, PDF, docx and (if RapidOCR is present) image text are extracted;
  unreadable/encrypted/huge files are skipped with a reason; text is split into overlapping chunks at paragraph
  or sentence boundaries.

## Feature: F2 - Incremental index
- Personas: P1
- Acceptance: first run indexes everything under the roots; a second run with no changes does no work; edited
  files are re-indexed, deleted files removed; exclusions above are enforced; progress and a final summary
  (new / updated / removed / skipped / errors) are reported.

## Feature: F3 - Hybrid search
- Personas: P1
- Acceptance: results combine keyword (BM25), semantic (embeddings), file-name and date matches; "from March",
  "last year", "pdf", "this week" in the question become filters/boosts; on the bundled test set
  "find the invoice from March" returns the right file in the top 3.

## Feature: F4 - Assistant tools and voice
- Personas: P1
- Acceptance: tools `search_files`, `index_files`, `index_status`; the router understands "find/search/where is
  ... " and "index my files" without the LLM; the reply names the best file and folder (spoken first line), lists
  the top results on screen; searching an empty index tells the user to run "index my files".
