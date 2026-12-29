# Sub-agent brief B200: Search stack

Read first: GOAL.md, design/proposal_002_retrieval.md, DECISIONS.md (D002),
db/papers/2023/demo23-example/ (entry format), db/aliases.yaml, db/subjects.yaml,
scripts/validate.py (output conventions).

## Environment (ready, do not install anything)

- Interpreter: system `python3`; every script you write must self-prepend `<repo>/.deps`
  to sys.path (root = parent dir of scripts/). PyYAML, fastembed, sqlite-vec there.
- Model: `BAAI/bge-small-en-v1.5`, already in `db/models/` (fastembed cache_dir).
  If fastembed attempts a hub fetch, set env HF_HUB_OFFLINE=1 or the local-files
  flag. threads=4. No network otherwise.
- sqlite-vec: `import sqlite_vec; con.load_extension(sqlite_vec.loadable_path())`.

## Files to create (only these; scripts/catalog_common.py allowed if shared helpers help)

1. `scripts/rebuild.py` — scans `db/papers/*/*/` (skip `_`-prefixed dirs). Deletes and
   rebuilds `db/catalog.sqlite`:
   - `papers(id PK, title, year, authors, venue, keywords, method, dataset,
     headline_result, subjects, tldr, path)`
   - `facets(subject, paper_id)` + index
   - FTS5 `fts_papers(id UNINDEXED, title, tldr, glosses, keywords, subjects)` —
     populate from entry files (glosses = concatenated tier-3 lines from summary.md).
   - emplace empty vec tables IF sqlite-vec loads: `vec_papers(vec float[384])` with
     rowid = papers.rowid; `vec_sections(paper_id, anchor, vec float[384])`.
   - Skip invalid entries with a warning + count; nonzero exit if 0 valid entries.
   - `--no-vecs` flag skips vec-table creation.
2. `scripts/embed.py` — for each paper not yet in `embed_progress(paper_id, kind, ts)`:
   - doc vector = embed(title + "\n" + tldr), … NO query prefix for documents.
   - per gloss line: embed(anchor + ": " + gloss).
   - One paper fully embedded before next (RAM bound); upsert into vec tables.
   - `--force` re-embeds all.
3. `scripts/search.py`:
   - args: `-q <text>` `-k N` (default 10) `-s <subject prefix>` `--aliases` `--deep`
     `--list-subjects`
   - BM25 (FTS5) + cosine (vec_papers; with `--deep` also vec_sections, hits reported
     with their anchor). Query vector uses the bge query prefix
     "Represent this sentence for searching relevant passages: ".
   - `--aliases`: expand terms via db/aliases.yaml groups into the FTS query (OR).
   - RRF fusion (1/(60+rank)); facet prefix filter via facets table.
   - Degrade gracefully: vec tables absent/empty -> BM25-only + stderr note.
   - Output one line per hit: `<id>  <score>  <subjects>  [<anchor>]  <title>`
     (anchor only for --deep section hits). `--list-subjects`: `subject<TAB>count`.
   - Exit 0 even with no hits (print "no hits" note).

## Tests (run, include verbatim in report)

Create NO new papers; existing entries must be untouched.
1. `python3 scripts/rebuild.py` then `python3 scripts/embed.py`
2. `python3 scripts/search.py -q "neural rerankers" -k 3`
3. `python3 scripts/search.py -q "vector search benchmark" --aliases`
4. `python3 scripts/search.py --list-subjects` and `python3 scripts/search.py -q "benchmark" -s cs/ai`
5. `python3 scripts/search.py -q "rerankers" --deep`

## Final reply (<= 350 tokens): files created, verbatim test outputs, deviations.
