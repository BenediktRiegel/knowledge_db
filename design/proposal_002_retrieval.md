# Design delta 002: Cross-subject retrieval & backend (amends proposal_001)

Approved architecture deltas. D002 in DECISIONS.md is authoritative.

## New components

1. `subjects.yaml` — curated subject taxonomy (tree, extensible). Enrichment assigns
   each paper 1..n subject paths (e.g. `cs/ml`, `bio/protein-folding`).
2. `aliases.yaml` — curated synonym groups, consumed at query time (OR-expansion).
3. `catalog.sqlite` additions:
   - FTS5 table over (id, title, tier-1 gloss, tier-3 glosses, keywords, subjects) — BM25.
   - `vec_papers` (sqlite-vec): one vector per paper = embed(title + tier-1 gloss).
   - `vec_sections`: one vector per section = embed(section gloss key line).
   - Embedding model: small local (bge-small or e5-small class, <=100MB weights,
     local inference, no service). Ingestion-time only.
   - `facets` table: subject path -> paper-id list (browse/enumeration via SQL).
4. `scripts/search.py` — the ONLY LLM-facing search interface:
   `search.py -q "<free text>" [-k N] [-s <subject prefix>] [--aliases] [--deep]`
   - Pipeline: alias expansion -> facet prefix filter -> BM25 + cosine (papers +
     sections with `--deep`) -> RRF fusion -> top-k one-line output:
     `<id>  <subject>  <anchor?>
  -> target section or subsection id, `--deep` also returns `vec_sections` rows.
   - Facet-only mode (no -q): enumerate facets / paper counts per subject.

## Ingestion delta (enrich stage gains)

- LLM enrichment additionally outputs `subjects: [paths, ...]` (must resolve against
  `subjects.yaml`; validator rejects unknown paths).
- New deterministic stage `embed.py` after validate: computes vectors into catalog.
- `rebuild.py` regenerates catalog (FTS, vec, facets) from paper files only.

## Access path (amended from 001)

1. `search.py -q "..."` (~0 input tokens) -> top-k compact lines (~150-250 tokens k=10)
2. Pick 1-2 hits, read tier-3 glosses (~20 tokens/section)
3. Read one section slice from `full.md` (~300-800 tokens).
Total: ~0.5-1.3k tokens per targeted cross-subject query.

## Backend verdict

Plain directories primary. S3/object storage rejected as primary; optional
`export.py` deterministic snapshot (tar.zst shards, catalog bundled) may target any
S3-compatible endpoint later. No change to paper-dir layout.

## Not in scope now (recorded, don't build)

- `related.py` (nearest-neighbor over vec index) — post-v1 feature, data already
  present.
- Graph/citation traversal — post-v1 (can store raw refs in meta now during
  extraction if convenient, no queries built).
