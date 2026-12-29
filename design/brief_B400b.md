# Sub-agent brief B400b: windowed enrich, type field, re-ingest real corpus

Read first: DECISIONS.md D007 (P2 = spec), scripts/ingest.py, scripts/split.py,
scripts/rebuild.py (B400a sections table), scripts/embed.py. B400a is done and merged.

## Environment

`export PATH=$PATH:/home/bene/.nvm/versions/node/v26.15.1/bin` (nested enrich pi calls).
`uv run python scripts/...`; no new deps.

## Tasks

1. **meta.type field** (schema addition):
   - Add optional `type: paper|survey|book` (default `paper`) to template + enrich
     prompt (LLM picks from doc structure/scale). validator: if present, must be one
     of the three values (new check h; absence allowed).
   - rebuild.py: add `type` column to papers table (plain column, not in FTS).
2. **Windowed enrich** (replaces single-call enrich for docs > 40k chars):
   - Window = 40k chars, 15k overlap. Window 0 additionally produces tldr/abstract/
     meta + type. Each window: one `pi -p glm-5.3-flash --thinking low --no-session
     --no-tools --no-extensions --no-mcp` call (existing CLI pattern), YAML-only reply.
   - Run split.py on the raw extracted text FIRST; pass candidate section TITLES
     visible in that window to the prompt; LLM returns per-title one-line glosses.
     TLDR/abstract only from window 0. Merge: dedupe identical anchors, keep first.
   - Failure handling: per window one retry; final failure of window 0 -> paper to
     `incoming/_failed/`; failure of a later window -> partial glosses + WARN line.
   - Window count logged per paper.
3. **Re-ingest the 8 real PDF-sourced entries** (fresh glosses + splitting under the
   new policy): for each: ensure `db/raw/<bibkey>/` holds the original; delete
   `db/papers/<year>/<bibkey>/`; `cp` (not mv) the raw PDF back into `incoming/`;
   then run `uv run python scripts/ingest.py` once per paper (or batch after copying
   all). Keep derived bibkey logic untouched (same ids expected).
4. **Refresh + verify** (report verbatim):
   - `uv run python scripts/rebuild.py`
   - `HF_HUB_OFFLINE=1 uv run python scripts/embed.py --force` (re-embed all)
   - `uv run python scripts/validate.py --all` (expect > 60 PASS with new check h)
   - Sections/gloss counts per real paper (expect >= 8 sections each; sutton18
     >= 12 chapter-like sections; meyer22 >= 12)
   - Two gloss lines quoted: one sutton18 chapter, one meyer22 section.

## Constraints

- Only touch: scripts/ingest.py (enrich windowing + type), scripts/validate.py
  (check h), scripts/rebuild.py (type column), db/papers/_template/, db/papers/<>
  entries being re-ingested.
- Do not delete fixtures; do not modify split.py/search.py/embed.py logic.
- Report <= 400 tokens: window counts, per-paper outcomes, validate summary, quotes.
