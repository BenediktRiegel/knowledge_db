# Open tasks (for a fresh agent)

Workflow: pick a task -> read its pointers (DECISIONS.md entries, files) ->
implement via sub-agent brief (README "Sub-agent delegation") -> verify against
the acceptance criteria -> append decision D0xx to DECISIONS.md -> git commit.
Note: `db/` is un-tracked data (D010) -- git commits cover code/governance only;
the live store changes only via scripts + on-disk edits, verified by validate.py.

## Open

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

**T5 -- Snapshot export (`scripts/export.py`; deferred since D002) -- now
MANDATORY (D010: db/ lives on disk only).**
Deterministic tar.zst bundle of db/papers + catalog + db/subjects.yaml +
db/aliases.yaml (exclude db/raw, db/models); optional push to an S3-compatible
endpoint only if env-configured (offline by default; S3 is a sink, never
primary -- D002 verdict). Acceptance: `export.py --out backups/` yields a
bundle restorable into /tmp (restore tested); README section added.
Pointers: D002, D007-P1, D010.

**T6 -- Staging audit pruning.**
`incoming/_staging/` keeps per-run enrich prompts + raw LLM replies (audit
trail, currently ~92K). Add `ingest.py --prune-staging [--keep 3]` keeping
newest N runs. Trivial.

**T7 -- Title cosmetics (sutton18).**
Meta title lost "(Second Edition)" during re-ingest (D008 note). Fix the one
meta.yaml + rebuild; or accept as-is and note here. Trivial.

**T8 -- Retrieval score floor.**
Cosine always yields top-k, so queries with no true match return flat,
near-uniform RRF scores (observed in T1 smoke: "Sparrow edge devices" listed
all 8 papers at ~0.015). Add a relevance floor in search.py (e.g. drop
cosine-only contributions whose normalized similarity is clearly below the
top gap / fixed threshold) so misses print a single "no hits" line instead of
confident noise. Acceptance: "Sparrow edge devices" -> "no hits"; real
queries unchanged; a couple of probes in a selftest if trivial. Pointers:
scripts/search.py, D010 observation.

## Done

**T1 -- Retire synthetic fixtures (2025-12-29, D010).** Deleted
demo23-example + chen24-sparrow entries and their raw; catalog rebuilt
(8 papers / 860 sections), offline re-embed, validate 56 PASS / 0 FAIL;
synthetic-title smoke queries return only real docs.

## Deferred / contingency (do NOT start without a new decision)

- GROBID metadata extraction -- only if LLM-extracted metadata proves weak (D002).
- Multilingual embeddings -- only when non-English papers arrive (bge-small = English).
- Parallel/batch ingest throughput -- when corpus > ~100 docs (currently sequential by design).
- Citation-graph queries -- depends on T4.
- aliases.yaml growth is operational upkeep: add domain synonym groups as the
  corpus domain widens (no code involved).
