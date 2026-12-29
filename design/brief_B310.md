# Sub-agent brief B310: Fix ingest.py crash bugs, re-ingest 4 failed PDFs

## Context

Read: scripts/ingest.py, logs/ingest_run1.txt (ERROR lines), ls incoming/_failed/.
First real-PDF batch: 4 papers ingested OK, 4 crashed with two symptom classes:

1. `TypeError: '<' not supported between instances of 'dict' and 'dict'`
   (chen_quantum_lstm.pdf, qEnv_structure.pdf) — likely a sorted()/min/max/ordering
   over list-of-dicts (glosses? keywords? bibtex fields?).
2. `ValueError: '<slug-like-string>' is not in list` (jerrum_et_al_power_lemma.pdf,
   meyer_et_al_survey.pdf) — an .index()/.remove() over anchors/subjects/keywords
   that assumes LLM output strings exist in a derived list; must degrade to warning +
   skip, never crash.

The top-level handler condenses exceptions to one-liners (hence no traceback).
Tracebacks are NOT diagnostic enough — improve permanently: log full traceback
(`traceback.format_exc()`) into the log on ERROR.

## Environment

- `uv run python scripts/ingest.py` (deps incl. fonttools; do not add more deps).
- Nested enrich calls need the pi CLI: first `export PATH=$PATH:/home/bene/.nvm/versions/node/v26.15.1/bin`.
- Reproduce: copy ONE failing PDF from incoming/_failed/ back into incoming/ and run
  ingest; iterate until root cause found. Keep runs short; failed papers stay
  recoverable (uncomment— no: just `mv` back as needed).

## Tasks

1. Reproduce + diagnose both symptom classes; fix in scripts/ingest.py:
   - dict-ordering: sort/compare by an explicit key (e.g. anchor/slug string), or drop
     the ordering if pointless.
   - missing-member lookups: replace .index()/.remove()/direct indexing with safe
     lookups; on missing gloss anchor/subject: drop that element with a clear warning
     line, keep going. Unknown `subjects[]` paths: drop invalid path + warn (validator
     would reject them anyway).
   - ERROR handler: append full traceback lines to the log.
2. After fixing: `mv incoming/_failed/*.pdf incoming/`, rerun
   `uv run python scripts/ingest.py` — all 4 must build entries. Do NOT touch the
   already-built papers (they archive their raws already; incoming only holds the 4).
3. Verify: `uv run python scripts/validate.py --all` — every entry passes; report the
   summary line. If a paper still fails enrich after your fixes (LLM-side), it lands
   in _failed/ again — then report which and why, do not retry more than once.

## Constraints
- Modify only scripts/ingest.py (+ brief-external .gitignore-level none). No new deps.
- Minimize stderr noise: pypdf "Ignoring wrong pointing object" warnings may be
  suppressed (log filter) if trivial: keep it simple — redirect pypdf logger level
  to ERROR inside ingest.py is allowed, nothing more.

## Final reply (<= 300 tokens): root causes, exact changes (function names), rerun
outcomes per PDF (built/failed + bibkey), validate summary line.
