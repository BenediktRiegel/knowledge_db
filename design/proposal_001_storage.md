# Storage design proposal (brief_001)

## 1. Storage layout

Plain markdown + YAML per paper (greppable, diffable, zero dependencies), one SQLite catalog for lookup only (regenerable).

```
db/
  catalog.sqlite            # rebuildable index; also mirrored as catalog.jsonl
  papers/<year>/<bibkey>/
    meta.yaml               # metadata
    summary.md              # hierarchical summaries
    full.md                 # fulltext, markdown, section-anchored
```

**ID:** `<firstauthor><year><shortslug>` (e.g. `smi23-crystalgnn`), derived from BibTeX key, stable and human-greppable.

**Granularity:** chunk = section/addressable heading path in `full.md`; each section carries a 1-line gloss in `summary.md`.

## 2. Access path

Targeted question ("what method does paper X use for Y?"):

1. `sqlite3 db/catalog.sqlite "select id, title, keywords from catalog where keywords like '%grnn%'"` (~150–300 tok for a few rows)
2. Read `meta.yaml` (~120 tok)
3. Read one matching 1-line section gloss via grep into `summary.md` (~100 tok)
4. Read that section only from `full.md` (~300–800 tok)

Total: typically **0.7–1.5k tokens**, vs 30k+ for a full PDF. Index is never read whole; grep/SQL does the filtering.

## 3. Schema

```yaml
# meta.yaml
id, title, authors [ ], year, venue, bibtex (raw), keywords [ ],
method, dataset, headline_result
```

`summary.md`: Tier-1 TL;DR (≤40 tok) → Tier-2 abstract+contributions (~150 tok) → Tier-3 per-section glosses (~20 tok each, with anchor paths).

`full.md`: cleaned markdown, headings map 1:1 to Tier-3 glosses via anchor slugs.

## 4. Pipeline

| Stage | Tool | Out |
|---|---|---|
| Import | `incoming/` drop dir (PDF, .bib, .tex) | staged files |
| Extract | `pdftotext -layout` / `pandoc` (TeX), GROBID optional | raw markdown |
| Enrich | one scripted LLM call per paper (seeded, logged prompts) | meta fields, 3-tier summaries |
| Structure | script: heading split, anchor slugs, gloss wiring → `summary.md`/`full.md` | entry dir |
| Validate | `validate.py`: schema check, anchors resolve, token budgets, dedup on (title, year) | pass/fail |
| Index | rebuild `catalog.sqlite` from meta.yaml files | catalog |

Deterministic stages are pure scripts; only Enrich uses an LLM. Every stage restartable and auditable per paper.

## 5. Rejections

- Vector/embedding IR — runtime service + opaque retrieval; violates offline & token-economy goals.
- Store-only-PDF — worst-case token cost per query.
- Postgres/elastic — external services, against constraints.
- One monolithic JSON — O(corpus) read cost, poor diffability.
- Paragraph-level chunks — 5–10× more units to index/gloss with little token saving over sections.

## 6. Open questions

1. GROBID (better metadata, Java dep) vs pure pdftotext + LLM extraction?
2. Keep only 10k-corpus index grep+SQLite, or query expansion via synonym file?
3. Is a "related-to" crossref field worth the enrichment cost now, or add at 10k?
