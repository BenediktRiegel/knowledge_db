# Sub-agent brief B400a: Section-splitting engine + section index + search spans

Read first: DECISIONS.md D007 (P2 = your spec), scripts/ingest.py, scripts/rebuild.py,
scripts/search.py, scripts/validate.py, db/papers/2023/wiedemann23-quantum-policy-iteration/
(good multi-section case), db/papers/2022/meyer22-survey-quantum-reinforcement-learning/
(bad case: nearly no sections from PDF text). No LLM calls in this task.

## Environment

`uv run python scripts/...`; no new deps; no network (HF_HUB_OFFLINE fine for embed);
do not re-run ingest/enrich — only rebuild/embed/search/validate on existing entries.

## 1. New `scripts/split.py` — deterministic heading/section engine

Input: markdown-ish text (as produced by ingest's extract+cleanup). Output: list of
sections: `(anchor, title, line_start, line_end)` over the FULL text (line numbers,
1-based, spans non-overlapping, together covering all body lines).

- Heading candidates, in order of strength:
  a) markdown `#..####` lines (existing TeX path keeps working),
  b) numbered: `^\s*(\d+(\.\d+)*)\.?\s+[A-Z]` (chapters/sections of books, surveys),
  c) ALL-CAPS runs: >= 4 letters, >= 60% uppercase, length 4-80, next non-empty line
     is prose (guards against column noise / acronym lines),
  d) keywords: Abstract, References, Appendices?, Appendix [A-Z]?, Conclusion(s)?,
     Introduction, Acknowledg(e)?ments?, Chapter \d+ as prefix variants.
- TWO-COLUMN PDF noise guard: a candidate is rejected if >30% of its words are
  1-3 chars or the line contains multiple double-space gaps (typical column gutters).
- Oversized section (> ~6000 chars of body): split at paragraph boundaries into
  ~3000-char leaf chunks, anchors `<slug>#c1`, `#c2`...; original heading becomes the
  parent anchor `slug` with a span covering its chunks.
- Anchor slugs = lowercase-hyphenated title, uniqueness via numeric suffix, matching
  ingest's existing slug rule (check (c) of validate.py: `[a-z][a-z0-9]*\d\d-` prefix only
  for paper ids — section anchors have no year, plain slugs).
- Self-tests (`python scripts/split.py --selftest`, keep in code): synth samples incl.
  ALL-CAPS headings, numbered book chapters (20 of them), a two-column gutter fragment,
  an oversized 9k body; assert heading counts, span coverage/overlap, chunk sizes.

## 2. Wire-in (surgical)

- `rebuild.py`: populate new `sections(paper_id, anchor, line_start, line_end)` from
  split.py over each entry's current full.md (fine to include existing entries;
  glosses NOT required for section rows). Keep vec tables behavior; key vec_sections
  rows remain anchor-based (unchanged embed.py mapping — but embed.py may now embed
  ALL sections even when enrich produced no gloss: embed the anchor's title line when
  no gloss exists; gloss text preferred).
- `search.py --deep`: section hits print span: `[anchor L<ss>-L<ee>]` (join sections
  table by paper_id+anchor; omit span only if join misses).
- `ingest.py` structure stage: replace its heading heuristic with split.py (same
  full.md layout; glosses attach to split anchors; enrich glosses that fail to match
  any split anchor keep current warn+drop behavior). Do NOT touch enrich/LLM parts.

## 3. Verify (report verbatim)

1. `uv run python scripts/split.py --selftest` output.
2. `uv run python scripts/rebuild.py` then `uv run python scripts/embed.py --force`
   — no failures; meyer22/sutton18 now show >8 sections each in embed log counts.
3. `uv run python scripts/search.py -q "quantum policy iteration" --deep -k 3`
   — spans visible on hits.
4. `uv run python scripts/validate.py --all` — same PASS totals as before (60).

## Constraints

Only files touched: scripts/split.py (new), scripts/rebuild.py, scripts/embed.py,
scripts/search.py, scripts/ingest.py (structure-stage internals only). No output
format breaks for non-deep search. Report <= 350 tokens.
