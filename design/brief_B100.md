# Sub-agent brief B100: Scaffold & schema

Implement repo scaffolding for `knowledge_db` in the current directory (repo root).
Read first: GOAL.md, design/proposal_001_storage.md, design/proposal_002_retrieval.md.

## Deliverables

1. Layout (all inside repo):
   - `incoming/` — drop dir for raw PDF/.bib/.tex (.gitkeep + 3-line README stub)
   - `db/papers/_template/` — documented template paper entry
   - `db/subjects.yaml` — seed subject taxonomy (tree, ~8-10 top-level fields, extensible)
   - `db/aliases.yaml` — seed alias groups (3 example groups)
   - `scripts/validate.py` — entry-point validator
   - `logs/` (.gitkeep)

2. Paper entry format (document in-place inside template):
   - `db/papers/<year>/<bibkey>/meta.yaml`: fields id, title, authors[], year, venue,
     bibtex (raw string), keywords[], method, dataset, headline_result, subjects[]
   - `summary.md`: tier-1 TL;DR (<=40 tokens) under `## TLDR`; tier-2 abstract +
     contributions (~100-150 tokens) under `## Abstract`; tier-3 under `## Glosses`
     as lines `- <anchor-slug>: <1-line gloss>`
   - `full.md`: markdown; `## <Section title>` headings; anchor slug = lowercase
     hyphenated title; every glosses slug must match one heading slug.

3. `scripts/validate.py` (python3, stdlib + PyYAML only; no network):
   - args: paper dirs, or `--all` to scan `db/papers/*/*`
   - checks (print PASS/FAIL each; non-zero exit on any FAIL):
     a) meta.yaml parses; all fields present with correct types
     b) id == directory name; `year` field == `<year>` dir component
     c) id matches `^([a-z][a-z0-9]*)([0-9]{2})-([a-z0-9-]+)$`, captured two digits
        == last two digits of year
     d) every `subjects[]` path exists in `db/subjects.yaml`
     e) `## TLDR` present in summary.md (non-empty); every glosses slug matches
        one `##` heading slug in full.md
     f) across scanned entries: no duplicate (title, year); no duplicate ids
     g) bibtex non-empty, contains `title`, starts with `@`

4. Example: create `db/papers/2023/demo23-example/` — tiny fabricated but valid content
   (all fields, 2 sections, 2 glosses). `validate.py` must pass on it.
   Do NOT put other files in `db/papers/`.

5. Run `python3 scripts/validate.py --all`; include output verbatim in report.

## Constraints

- Create exactly the listed files; touch nothing else except .gitkeep files.
- No network, no external services, no pip installs (PyYAML assumed available).

## Final reply (<= 300 tokens)

Created-files list, exact validate invocation, any spec deviations with reason.
