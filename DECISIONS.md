# Decision log

## D001 — Thinking-level & delegation strategy (2025-12-28)

**Context:** Goals require storage design (high complexity), token-minimal retrieval
(pivotal constraint), literature pipeline (medium). Token minimization includes
reasoning tokens. Corpus target: ~1k papers, scalable beyond.

**Decision:** Hybrid delegation model:
- Main agent: `low` default, `medium` fallback, spike to `high` only for single-turn
  pivotal integration decisions.
- Design exploration: sub-agent via tmux, `glm-5.3` @ thinking `high`.
- Implementation: sub-agent via tmux, `glm-5.3-flash` @ thinking `low`/`minimal`.
- Sub-agent briefs must state explicit output budget + constraints
  (token-minimal retrieval, ~1k papers, scalable).
- Main agent verifies all sub-agent output before integration.

**Rationale:** Sub-agent briefs are bounded written token costs; exact thinking-level
control per spawn; avoids expensive `high` reasoning leaking into main-agent trivial
turns. Matches AGENTS.md outsourcing rule.

**Alternatives rejected:** Main agent at `high` throughout (high reasoning-token burn
across full context); fixed single level for all tasks (no per-phase optimization).

## D002 — Cross-subject retrieval architecture & storage backend (2025-12-28)

**Context:** Corpus spans heterogeneous subjects. Literal grep cannot route queries
across vocabularies; LLM-side triage over all `meta.yaml` costs O(corpus) tokens
(~120k/query at 1k papers). Computing power + storage declared cheap vs LLM tokens.

**Decision:**
1. Single LLM-facing search surface `scripts/search.py`: facet routing (subject
taxonomy `subjects.yaml`) + BM25 (SQLite FTS5) + local embeddings (small local model,
ingest-time only, vectors in `catalog.sqlite` via sqlite-vec) + alias expansion
(`aliases.yaml`), fused via RRF, top-k compact one-line-per-hit output. LLM never
reads indexes.
2. Storage backend: plain POSIX directories stay primary. S3/object storage rejected
as primary (no partial reads, breaks grep/diff anchors, HTTP hop per read, no
benefit < ~1M files). Optional deterministic `export.py` snapshot to S3 later.
3. Open questions resolved: no GROBID in v1 (LLM extraction + validate.py); aliases
now (necessitated by cross-subject search); related-papers deferred (NN query over
existing vec index, zero ingest cost).
4. Estimated spend per targeted cross-subject query: ~0.5–1.3k LLM tokens.

**Rejected:** embeddings-only (fails exact/technical terms, no browse), facet-only
(vocabulary mismatch), LLM triage (token cost), S3-primary (above), external services
Postgres/ElasticSearch/hosted-vector-DB (offline constraint).

## D003 — B100 scaffold accepted (glm-5.3-flash @ low, 84s) 2025-12-28

Scaffold + validator implemented per brief, verified independently (re-ran
`validate.py --all`: 6 PASS / 0 FAIL). Accepted micro-decisions:
- `validate.py --all` skips dirs starting with `_` (protects `_template/`).
- Dedup check normalizes titles (whitespace collapse + casefold); silent unless violated.
- Bibtex check = starts with `@` + contains `title` (case-insensitive).
- Subjects validated node-by-node against `db/subjects.yaml` tree.
Example entry `db/papers/2023/demo23-example/` kept as reference + fixture.
Next: B200 (search stack) and B300 (pipeline) may run in parallel.

## D004 — B200 + B300 accepted; env/pipeline decisions (2025-12-28)

Both agents ran in parallel (`glm-5.3-flash` @ low).

**Environment setup (pre-spawn, by main agent):**
- Repo-local `.deps/` via `pip install --target` (python3-venv unavailable);
  scripts self-prepend it to sys.path. Gitignored.
- Embedding model `BAAI/bge-small-en-v1.5` downloaded once to `db/models/`
  (fastembed cache_dir, 65 MB, gitignored). fastembed/ONNX chosen over
  torch/sentence-transformers (RAM/disk budget). No torch on this machine.

**B200 search stack accepted** after independent integrated test: rebuild (FTS5
+ vec tables), embed (paper + section vectors, progress table, --force, RAM-safe
one-paper batches), search.py - BM25+RRF+cosine, aliases, facets, --deep, graceful
degradation. sqlite-vec loaded via loadable_path in-process.

**B300 ingest accepted:** scan incoming -> extract (pdftotext/pypdf fallback,
pandoc/raw-text fallback) -> enrich via nested `pi -p glm-5.3-flash @prompt`
(YAML-only, retry+repair, failures -> incoming/_failed) -> structure/meta.yaml
+3-tier summary+anchored full.md -> validate -> raw archived to db/raw/<bibkey>/.
Accepted sub-agent decisions: hetzner provider extension must stay enabled in
enrich subprocess; consumed .bib side-cars archived with raws; staging replies
kept in incoming/_staging for audit. Deferred stage: pipeline does NOT touch
catalog; main agent runs rebuild+embed after ingest (avoids index-ownership races).

**Open items**
- `chen24-sparrow-tiny-retrieval-index` is a fabricated ingest fixture (2024) —
  keep as reference or delete at first real-paper batch.
- Real-PDF smoke test not yet done (only .tex fixture); pypdf fallback untested
  against a real scientific PDF.

## D005 — uv environment replaces .deps workaround (2025-12-28)

**Context:** `.deps/` + sys.path injection existed because python3-venv/ensurepip was
broken on this box. uv (pre-installed, 0.14.0) creates venvs without ensurepip.

**Decision:**
- Standard uv project: `pyproject.toml` + `uv.lock` + `.python-version` (3.12
  pinned) tracked in repo; runtime deps: fastembed, sqlite-vec, pyyaml, pypdf.
- `.venv/` gitignored; `.deps/` removed (~230 MB) after migration.
- Scripts' `.deps` sys.path injection made conditional (catalog_common.py,
  ingest.py incl. subprocess PYTHONPATH) — no-op now, kept as legacy fallback path.
- **Canonical invocation**: `uv run python scripts/<x>.py` (uv auto-syncs venv from
  lock; interpreter = system 3.12).

**Verification:** validate 12/12 PASS, rebuild + vec tables, `embed.py --force` under
`HF_HUB_OFFLINE=1` (model cache in db/models confirmed offline-sufficient), search
ranking correct — all through the fresh venv.

## D006 — First real-PDF batch ingested (2025-12-29)

Input: 8 PDFs (7 papers + RLbook2020, 548p). Run 1: 4 built / 4 crashed (two bug
classes). B310 (glm-5.3-flash): dict-ordering in gloss handling, unsafe .index()
lookups + tuple unpack fixed; ERROR handler now logs full traceback; pypdf warning
noise suppressed; 3 selftest regressions added. Runs 2+3: all papers built.

**State:** 10 valid entries (8 real + 2 synthetic fixtures), 60 PASS; catalog rebuilt
(doc + 19 section vecs); searches verified: semantic paraphrase ("quantum methods to
speed up sampling" -> montanaro15 first), lexical (jerrum86), facets, aliases.
meyer22 TLDR/abstract quality checked manually — good.

**Open items (for next design session):**
(a) sutton18 (book, 548p -> 40k-char cap) is a coarse pseudo-entry — decide book/
large-doc policy (chapter-level chunked ingestion) instead of ad-hoc.
(b) PDF section-splitting heuristic thin: most real PDFs yielded doc + 1 section
vector → `--deep` granularity limited vs .tex fixture. Improve heading heuristics
(two-column/all-caps layouts) or gloss per chunk.
(c) 62p survey gloss coverage partial due to same 40k cap as (a).

## D007 — Directory scheme kept; large-doc/chunk policy (2025-12-29)

**P1 — Directory scheme question (`<year>/<authorshort><yy>-<slug>/`): keep.**
Rules codified:
- ID immutable after first successful ingest; collisions get -2/-3 suffix; no renames.
- `<year>/` partition = browsing index only; `meta.yaml: year` authoritative
  (validator enforces equality at creation).
- Slug <= 5 hyphenated words.
- Subject axis deliberately NOT mirrored in tree (papers are multi-subject);
  facets/search.py SQL owns it.
- Rationale: self-describing IDs are greppable/memorable and save a meta read for
  disambiguation; year caps dir size; flat dirs fine to 10k papers.

**P2 — Large-document policy (main agent @ high, per D001):**
1. No schema fork for books: `meta.type: paper|survey|book` (default paper);
   chapters serialize as `##` sections of the same full.md.
2. Sections first-class in catalog: deterministic `sections(paper_id, anchor,
   line_start, line_end)` (rebuildable from files); search --deep emits `L<ss>-L<ee>`
   spans -> consumers read exact line ranges (bounded 300–1000-token slices, no new
   tools).
3. Enrich sliding windows: 40k chars, 15k overlap, one flash@low call per window;
   ~550-page book ≈ 6 windows, one-time cost.
4. Oversized sections (> ~6k chars) auto-chunk ~3k, paragraph-aligned,
   pseudo-anchors `<slug>#cN`.
5. PDF heading heuristics reworked: numbered/ALL-CAPS/two-column aware.
6. Migration: re-ingest all PDF-sourced entries from db/raw originals after B400.
Implementation split: B400a (split.py, sections table, search spans — no LLM parts),
B400b (enrich windows, type field, re-ingest run). Worst-case targeted-read budget
stays in the 0.5–1.5k-token band.

## D008 — B400b/c saga: abort postmortem + P2 amendments (2025-12-29)

**Incident:** B400b agent implemented windowed enrich but its process aborted
mid-run (provider stream failure), leaving: shape bug (dict-indexed tuples in
windowed_enrich), all 8 re-ingests in _failed/, a stray non-canonical entry, and a
stale catalog. Compounding risk: NO git baseline existed to diff against.
**Mitigations now permanent:** initial commit f828998 created;
db/raw excluded from git (binaries; on-disk originals are the assets),
design/briefs/logs tracked as provenance.

**Design amendments (to D007-P2):**
1. **Skeleton mode:** docs > 200k chars enrich over headings+first-2k per section.
   The full-window estimate was 10x off in practice: RLbook extracts to 1.57M chars
   → 63 windows ≈ ~700k LLM tokens for ONE book (violates token economy).
   Skeleton → 10 windows, one-time. meyer22 (200,548 chars) also hits skeleton mode —
   acceptable; revisit threshold if survey deep-glosses disappoint.
2. **Canonical key reuse:** re-ingest must reuse the oldest db/raw/<bibkey> dir's key
   (first ingest wins). Added after the stray `chen23-quantum-deep-recurrent`
   (LLM re-picked slug, violating D007-P1 immutability). Stray removed.
3. **Year pin guard** (from jerrum 2086 slip): extracted year plausible-range check in
   structure stage

**B400c outcome (verified independently):** 8/8 docs rebuilt under canonical ids
(RLbook: book type, 603 sections; meyer22 survey 78; montanaro15 29; others 20-57),
validate 10 entries 70 PASS / 0 FAIL (check h = type), catalog rebuilt, 868 section
vectors embedded, _failed empty. Deep-search spot check: 'quantum speedup monte
carlo' → RLbook ch.5 `L5564-L5618` (~55-line read target) — the bounded-slice design
goal confirmed working on a full textbook.

**Next options:** retire synthetic fixtures (demo23, chen24-sparrow);
consumer README (search CLI as the LLM interface doc); related-papers NN feature
(now nearly free over the vec index); lower/adjust skeleton threshold decision.

## D009 — Onboarding docs (2025-12-29)

Repo prepared for fresh-agent onboarding:
- README.md (new): system overview, repo map, uv quickstart, AI consumer
  retrieval interface protocol (search -> gloss -> line-span reads), data model
  invariants, sub-agent delegation pattern incl. all operational gotchas
  (pi PATH, hetzner extension, baseline-commit discipline).
- TASKS.md (new): single actionable backlog. Open: T1 fixtures retirement (owner
  approval pending), T2 related-papers NN, T3 skeleton quality verification,
  T4 references extraction, T5 snapshot export, T6 staging pruning, T7 title
  cosmetics. Deferred/contingency: GROBID, multilingual model, batch ingest,
  citation graph, alias growth. Resolves D008's "consumer README" option.
- Sweep verified: _failed/ empty, no stray db/raw dirs, _staging 92K, validate
  70 PASS unchanged, git tree clean before this commit.

## D010 — T1 executed; db/ de-tracked + history purged (2025-12-29)

**Owner directives:** approve T1 (fixture retirement); un-track entire db/
(new .gitignore entry, subsuming earlier db/models/ + db/raw/ lines); purge db/
from all commit history.

**T1 executed:** deleted db/papers/2023/demo23-example, db/papers/2024/
chen24-sparrow-tiny-retrieval-index, db/raw/chen24-sparrow-*; catalog rebuilt:
8 papers / 860 sections; offline re-embed; validate 8 entries 56 PASS / 0 FAIL;
smoke queries for retired titles return only real docs.

**Consequence (accepted):** the knowledge base — entries, catalog, taxonomy,
aliases, template — lives on DISK ONLY; git carries code + governance. T5
snapshot export is promoted to mandatory backup step.

**New backlog T8:** cosine-always-returns-top-k means empty-result queries
come back flat/near-uniform ("Sparrow edge devices" scored all 8 papers
~0.015) — add a relevance floor + explicit "no hits" output in search.py.

**Git:** history rewritten across all commits (filter-branch index-filter
`git rm -r --cached db`), refs/original + reflog cleared, gc --prune=now.

## D011 — Incident: history purge also deleted working-tree db/ (2025-12-29)

**What happened:** D010's filter-branch rewrite removed db/ from all commits as
intended — but its final checkout step ALSO deleted the formerly-tracked db/
files from the working tree. My assumption that --index-filter leaves the
worktree untouched was wrong for the post-rewrite checkout.

**What survived (by design insurance):** db/raw originals of all 8 docs and
db/models (both gitignored — checkout does not touch untracked). Lost: the
formatted entries, catalog, subjects/aliases configs.

**Recovery (~35 min, zero data loss):** configs + _template reconstructed
verbatim from known formats; all 8 docs re-ingested from db/raw (canonical keys
auto-reused); catalog rebuilt: 8 papers / 863 sections (sutton18 606, meyer22 78),
validate 8 entries 56 PASS / 0 FAIL, offline re-embed; signature deep-search
result reproduced (RLbook ch.5 L5564-L5618). The redundant enrich cost ≈ 34
flash calls — recoverable waste, to be prevented by the rule below.

**Permanent ops rules:**
1. Before ANY destructive git op (history rewrites, hard resets): snapshot the
   data store — `tar czf backups/db-<ts>.tar.gz db/` — until T5 automates it.
2. filter-branch/any history rewrite implies a checkout: never assume the
   working tree is untouched.
3. Derived store stays rebuildable + raws archived = the self-healing property
   that made recovery possible. Keep those invariants non-negotiable.

## D012 — Git = code/docs/design only; run outputs purged (2025-12-29)

**Owner directive:** commits may contain code, docs and design decisions — but
nothing produced by running the code. Supersedes the D008/D009 "logs as
provenance" tracking.

**Executed:** verified tracked inventory → `logs/*` was the remaining produced-
by-runs set (13 files: agent reports + ingest logs). Sequence: tar snapshot first
(backups/prefilter-*.tar.gz, 130M, db+logs), `logs/` added to .gitignore,
`git rm --cached` untrack (files stay on disk), THEN filter-branch purge of
`logs/` from all commits + reflog/gc. D011 lesson applied: purge targets must be
already-untracked so the post-rewrite checkout cannot delete them — all 12
files survived on disk.

**Verification:** 0 tracked logs files; 0 logs objects anywhere in history;
8 commits intact (messages preserved, hashes rewritten); worktree clean.

**Kept as authored (classification under the new rule):** tests/fixtures/
(authored test inputs = code), incoming/.gitkeep + README.md (docs/marker),
design/briefs (authored intent), everything under docs governance. `db/` was
already untracked via D010.

**Ops consequence:** fresh clones have no `logs/` dir (mkdir -p before redirect
outputs — noted in README) and no `db/`; restore paths = db/raw re-ingest or the
backups/ snapshots; T5 remains the durable fix.

## D013 — Published to origin/main (2025-12-29)

Remote: github.com:BenediktRiegel/knowledge_db.git. Context: pre-push,
origin/main held a single GPG-signed root (ca1ce28: LICENSE only, made on
GitHub). Our twice-rewritten root has the IDENTICAL tree (675166…) and hash
difference solely from the GPG signature being dropped by filter-branch — so no
content conflicts existed anywhere; a merge of unrelated histories would have
created a pointless double-root.

**Executed:** `git push --force-with-lease origin main` (ca1ce28 → 29e2b7a).
**Verified:** main == origin/main (YES); db/logs objects reachable on remote: 0
(D012-compliant); commit messages/chain intact.

**Note:** root commit on remote is now unsigned — GPG signatures cannot survive
history rewrites. Re-signing possible later if desired (user decision).
