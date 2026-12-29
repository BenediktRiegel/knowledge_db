# Open tasks (for a fresh agent)

Workflow: pick a task -> read its pointers (DECISIONS.md entries, files) ->
implement via sub-agent brief (README "Sub-agent delegation") -> verify against
the acceptance criteria -> append decision D0xx to DECISIONS.md -> git commit.

## Open

**T1 -- Retire synthetic fixtures. Needs owner approval (data deletion).**
`db/papers/2023/demo23-example`, `db/papers/2024/chen24-sparrow-tiny-retrieval-index`
(+ its `db/raw/` dir) are fabricated entries sitting in the real corpus; consumers
can quote them as fact. Recommendation: delete both; `tests/fixtures/` stays as
the pipeline test vehicle. Acceptance: entries + catalog/vec rows gone,
--force re-embed, `validate --all` passes, smoke searches return no synthetic
hits. Pointers: D003, D004.

**T2 -- related-papers query (`scripts/related.py`).**
`related.py <bibkey> [-k 5] [-s subject prefix]`: cosine nearest neighbors over
vec_papers, read-only over catalog, no ingest changes. Near-zero cost now that
the vec index exists. Acceptance: sensible neighbors for montanaro15;
documented under README "AI consumer retrieval interface". Pointers: D002
rejection note (no *service*: this is in-process sqlite-vec), D008 next options.

**T3 -- Skeleton quality verification (meyer22).**
The 62p survey hit skeleton mode at 200,548 chars (D008). Spot-read 5
late-section glosses; run 2 queries on known late-survey topics and check hits
land on the right sections (title-embedding fallback covers unglossed ones).
If too shallow: raise section lead 2k -> 4k or threshold 200k -> 300k.
Acceptance: verdict + any threshold change logged as D0xx. Pointers:
scripts/ingest.py skeleton mode, db/papers/2022/meyer22-*/.

**T4 -- References extraction (enables future citation features).**
Ingest/enrich prompt additionally returns `references: [{authors, year, title}]`
(best-effort parse of the References section, cap ~100); optional meta field;
no graph queries yet. Acceptance: re-ingest of montanaro15 populates
references; validator accepts the optional field. Pointers:
design/proposal_002_retrieval.md "Not in scope", D008 next options.

**T5 -- Snapshot export (`scripts/export.py`; deferred since D002).**
Deterministic tar.zst bundle of db/papers + catalog + config (exclude db/raw,
db/models); optional push to an S3-compatible endpoint only if env-configured
(offline by default; S3 is a sink, never primary -- D002 verdict).
Acceptance: `export.py --out backups/` yields a bundle restorable into /tmp
(restore tested); README section added. Pointers: D002, D007-P1.

**T6 -- Staging audit pruning.**
`incoming/_staging/` keeps per-run enrich prompts + raw LLM replies (audit
trail, currently only ~92K). Add `ingest.py --prune-staging [--keep 3]` keeping
newest N runs. Trivial.

**T7 -- Title cosmetics (sutton18).**
Meta title lost "(Second Edition)" during re-ingest (D008 note). Fix the one
meta.yaml + rebuild; or accept as-is and note here. Trivial.

## Deferred / contingency (do NOT start without a new decision)

- GROBID metadata extraction -- only if LLM-extracted metadata proves weak (D002).
- Multilingual embeddings -- only when non-English papers arrive (bge-small = English).
- Parallel/batch ingest throughput -- when corpus > ~100 docs (currently sequential by design).
- Citation-graph queries -- depends on T4.
- aliases.yaml growth is operational upkeep: add domain synonym groups as the
  corpus domain widens (no code involved).
