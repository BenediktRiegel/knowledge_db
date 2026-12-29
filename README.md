# knowledge_db

Storage system + ingestion pipeline that lets AI agents query a corpus of
scientific literature with minimal token spend. Retrieval is hierarchical:
compact search hits -> one-line glosses -> exact line-span reads. Typical
targeted query: ~0.5-1.5k tokens (vs ~30k for re-reading a full PDF).

Status: v1 operational -- 8 real entries (incl. a 548-page book; synthetic
fixtures retired, D010), 860 section vectors.

Authority chain: GOAL.md (goals) -> DECISIONS.md (design log D001-D009,
append-only; read before changing any design) -> design/ (proposals + agent
briefs, provenance) -> TASKS.md (open work). Working rules: AGENTS.md.

## Repo map

Everything under `db/` is the data store: on disk only, NOT git-tracked
(owner decision D010). Backup path = TASKS T5.

| path | contents |
|---|---|
| `GOAL.md`, `AGENTS.md`, `DECISIONS.md`, `TASKS.md` | governance |
| `db/papers/<year>/<bibkey>/` | entries: `meta.yaml`, `summary.md`, `full.md` |
| `db/raw/<bibkey>/` | original source files (kept on disk; NOT git-tracked) |
| `db/catalog.sqlite` | rebuildable index: papers, FTS5, facets, sections, vec |
| `db/subjects.yaml`, `db/aliases.yaml` | taxonomy + query-time synonym groups |
| `db/models/` | local embedding model cache (gitignored; offline works) |
| `scripts/` | validate, ingest, split, rebuild, embed, search |
| `design/` | proposal_001/002 + briefs B100..B400c (what each agent was asked) |
| `tests/fixtures/` | synthetic `.tex`+`.bib` pipeline fixture |
| `logs/` | run outputs: sub-agent reports + ingest logs — UNTRACKED (D012) |

## Commands (uv-managed, python 3.12 pinned)

```
uv sync                                    # create .venv from uv.lock
uv run python scripts/validate.py --all     # schema/wiring checks (nonzero exit on FAIL)
# ingest: drop PDF/.tex/.bib into incoming/, then:
export PATH=$PATH:$HOME/.nvm/versions/node/v26.15.1/bin    # pi CLI for enrich calls
uv run python scripts/ingest.py            # extract -> enrich(LLM) -> structure -> validate
uv run python scripts/rebuild.py           # rebuild catalog from files (deterministic)
HF_HUB_OFFLINE=1 uv run python scripts/embed.py   # vectors into catalog (model in db/models)
uv run python scripts/search.py -h          # retrieval interface (section below)
```

Enrich LLM = glm-5.3-flash via local `pi` CLI (hetzner provider extension must
stay enabled). All other stages deterministic; everything but `enrich` is
restartable/idempotent; catalog is always rebuildable from paper files alone.

## AI consumer retrieval interface

1. `uv run python scripts/search.py -q "<free text>" -k 10`
   RRF-fused BM25 (SQLite FTS5) + cosine (local vectors). One line per hit:
   `<bibkey>  <score>  <subjects>  <title>`.
2. `search.py --deep -q ...` adds section-level hits carrying exact spans:
   `[<anchor> L<start>-L<end>]`.
3. Read the slice: `read db/papers/<year>/<bibkey>/full.md` with
   `offset=<start> limit=<end-start+1>` (bounded 300-1000-token reads), or a
   one-line gloss: `grep "<anchor>" db/papers/<year>/<bibkey>/summary.md`.
4. Extras: `--aliases` (synonym expansion from db/aliases.yaml),
   `-s <subject>` facet-prefix filter, `--list-subjects` enumerates coverage.
   Graceful BM25-only fallback if vectors are unavailable.

Rules: never read whole `full.md` to answer a narrow question (defeats the
token budget); never grep the catalog directly (SQL/schema may change).

## Data model & invariants

- Entry: `meta.yaml` (id, title, authors[], year, venue, bibtex, keywords[],
  method, dataset, headline_result, subjects[], optional `type:
  paper|survey|book`); `summary.md` (TLDR <=40 tok; abstract ~150; per-section
  glosses `- <anchor>: <gloss>`); `full.md` (sections; oversized sections auto-
  chunked with pseudo-anchors `<slug>#cN`).
- IDs `<firstauthor><yy>-<slug>` are immutable after first ingest; re-ingest
  reuses the oldest matching `db/raw/<bibkey>` key (D007-P1, D008). Path year
  = browsing index; `meta.year` is authoritative.
- Docs >200k chars enrich over a deterministic skeleton (all headings + first
  ~2k chars per section) to bound LLM cost; full text is still split, indexed
  and retrievable (D008 amendments).
- Offline: model cache in `db/models` works with `HF_HUB_OFFLINE=1`; enrich
  uses the local pi/glm API; no query-time network except none at all.

## Sub-agent delegation (how work is done here)

Main agent designs and verifies; code is implemented by spawned sub-agents
(AGENTS.md, D001). Pattern:

```
tmux new-session -d -s <name> 'pi -p --model z-ai/glm-5.3-flash --thinking low \
  --no-session @design/brief_<ID>.md > logs/<name>_out.txt 2>&1'   # then poll tmux
# (`mkdir -p logs` first — the dir is untracked, a fresh clone has none)
```

Brief template: `design/brief_B400c.md` (context, environment, deliverables,
tests, report budget; <=~500 tokens). Design exploration: glm-5.3 @ high.
Implementation: glm-5.3-flash @ low/minimal. Verify every result before
integrating; commit a git baseline every milestone (lesson of D008).

**Ops rule (D011):** before any destructive git operation (history rewrites,
hard resets), snapshot the data store first:
`tar czf backups/db-$(date +%s).tar.gz db/` (until T5 automates backups).
