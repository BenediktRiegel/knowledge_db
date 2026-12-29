# Sub-agent brief B400c: Finish windowed enrich + re-ingest (continuation after abort)

## Context

B400b implemented windowed enrich in scripts/ingest.py but the agent process aborted
mid-task. State left behind:
- scripts/ingest.py: `windowed_enrich()` has a shape bug at line 252 (~
  `sec["heading_line"]`): expects dicts; `split.py` returns section TUPLES
  `(anchor, title, line_start, line_end)` (+ maybe dict style elsewhere — read the
  actual producers and normalize at ONE boundary; per-window windows crashed with
  `TypeError: list indices must be integers or slices, not str`).
- All 7 real PDFs sit in `incoming/_failed/` (their `db/raw/&lt;bibkey&gt;/` archives intact).
- A stray re-ingested entry `db/papers/2023/chen23-quantum-deep-recurrent/` exists
  (LLM re-picked a different slug than the canonical `chen23-quantum-deep-recurrent-rl`).
- Catalog is stale (10 rows vs 3 dirs) — do not rebuild until entries are back.

Read first: scripts/ingest.py (windowed_enrich + selftests), scripts/split.py
(section output shape), DECISIONS.md D007.

## Tasks

1. Fix the shape mismatch in windowed_enrich (normalize sections ONCE at entry —
   accept the tuple shape exported by split.py; keep selftests green:
   `uv run python scripts/ingest.py --selftest`).
2. **Skeleton mode for book-class docs** (design correction D007/amended):
   if extracted text > 200_000 chars: enrich a deterministic skeleton text =
   all section headings + the first 2000 chars of each section body (from
   split.py sections). Then run the standard windowed enrich over the skeleton.
   Log `skeleton mode: N chars, M windows`. RLbook must land <= 10 windows.
   Docs <= 200_000 chars: full sliding windows exactly as implemented (meyer ~3).
3. **Canonical id reuse**: if the incoming filename (basename) matches a file in
   any `db/raw/*/` dir(s), reuse the OLDEST such `db/raw/<bibkey>` dir's bibkey
   (first ingest wins; D007 immutability). Otherwise derive as usual.
   Then delete the stray `db/papers/2023/chen23-quantum-deep-recurrent/` entry
   AND `db/raw/chen23-quantum-deep-recurrent/`, and let re-ingest rebuild it
   under the canonical `chen23-quantum-deep-recurrent-rl`.
4. Re-ingest: `mv incoming/_failed/*.pdf incoming/`; run
   `uv run python scripts/ingest.py` (PATH should include
   /home/bene/.nvm/versions/node/v26.15.1/bin for pi). All 8 must build under
   canonical keys, none left in _failed.
5. Refresh + verify (report verbatim):
   - per-doc: windows used (or skeleton windows), built bibkey
   - `uv run python scripts/validate.py --all` (expect >= 60 PASS with check h)
   - `uv run python scripts/rebuild.py` + `HF_HUB_OFFLINE=1 uv run python scripts/embed.py --force`
   - sections count per real paper (>= 8 each; sutton18 >= 12)
   - `uv run python scripts/search.py -q "quantum speedup monte carlo" --deep -k 2` (spans visible)

## Constraints

Only touch scripts/ingest.py internals + the stated entry deletions. No new deps.
No fixture deletions. Report <= 400 tokens.
