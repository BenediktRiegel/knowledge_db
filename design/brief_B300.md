# Sub-agent brief B300: Ingestion pipeline

Read first: GOAL.md, design/proposal_001_storage.md (§4), design/proposal_002_retrieval.md,
db/papers/_template/, db/papers/2023/demo23-example/, scripts/validate.py, db/subjects.yaml.

## Environment

- System `python3`; self-prepend `<repo>/.deps` to sys.path (pypdf, PyYAML there).
- `pdftotext`/`pandoc` NOT installed. Use `shutil.which` preferences: PDF → pdftotext
  if present else `pypdf` (text extraction); TeX → pandoc if present else raw text read
  (the enrich step cleans it). .bib → parse with `bibtexparser` IF available in .deps,
  else minimal regex parser (entry blocks, title/author/year fields). Do not install.
- Enrich LLM = this repo's own CLI (network API allowed for it only):
  `pi -p --model z-ai/glm-5.3-flash --thinking low --no-session --no-tools
  --no-extensions --no-mcp -- @<promptfile>`
  Run it with subprocess (timeout 300s, cwd = repo root).

## File to create: scripts/ingest.py (only this one file)

Stages, scanning non-recursive `incoming/` (skip `_`-dirs; no args needed):

1. **classify**: .pdf/, .tex/, .bib files. A .bib is treated as metadata side-car for
   every non-.bib file in the same run (and also ingests its own entries if no pairing
   makes sense — skip standalone .bib-only runs with a notice instead).
2. **extract**: per §Environment. Produce plain text (<= ~40k chars; if longer, keep
   first 25k + last 5k) for .pdf/.tex.
3. **enrich**: write prompt to `incoming/_staging/prompt.md`:
   - Structure: task description (fill placeholders), then "--- BIBTeX ---" section
     (if any), then "--- TEXT ---" with extracted text. Demand ONLY a fenced
     ```yaml block, keys:
     `meta: {title, authors[list], year, venue, method, dataset, headline_result,
     keywords[list], subjects[list]}` (subjects: paths from db/subjects.yaml),
     `tldr` (<=40 tokens), `abstract` (100-150 tokens), `slug` (3-5 hyphenated words
     from title), `glosses: [{anchor, text}]` (top-level sections, 1 line each).
   - Parse yaml block from reply; on failure one retry; then move source to
     `incoming/_failed/` and continue.
4. **structure**: bibkey = f"{slug(first-author lastname)}{yy}-{slug}" using the same
   slug rule as scripts/validate.py check (c) regex: `^[a-z][a-z0-9]*[0-9]{2}-[a-z0-9-]+$`.
   If id exists -> suffix -2, -3... If (title, year) already in db/papers/ scan ->
     treat as duplicate: archive raw, skip entry, log notice.
   Assemble `db/papers/<year>/<bibkey>/`: meta.yaml (all fields incl. raw bibtex
   pass-through if available, else synthesized `@misc{...}`), summary.md (3 tiers:
   `## TLDR`, `## Abstract`, `## Glosses` with `- <anchor>: <gloss>` lines), full.md:
   split extracted text into `## <Title>` sections by heading heuristics (markdown
   headings or ALL-CAPS lines); re-slug anchors to match glosses; plain body kept
   verbatim otherwise. Move original source file to `db/raw/<bibkey>/`.
5. **validate**: subprocess `python3 scripts/validate.py --all` — if the new entry
   FAILs any check, move its dir to `incoming/_failed/` and keep raw archived.
6. Do NOT touch db/catalog.sqlite (rebuild/embed belongs to another agent).

## Test (include key outputs verbatim in report)

Create `tests/fixtures/sample_paper.tex` (tiny fake multi-section paper) +
`tests/fixtures/refs.bib`, copy both into `incoming/`, run `python3 scripts/ingest.py`.
Result: new valid entry under db/papers/ (stays, becomes a second fixture), raw files
archived, validate --all passes (incl. demo23). If the enrich LLM call fails
environmentally, still demonstrate stages 1-2 run and structure functions with a
unit-style self-test, and say so.

## Final reply (<= 350 tokens): file created, test evidence, deviations.
