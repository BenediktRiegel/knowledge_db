# Sub-agent brief: Storage design proposal (Phase 1)

You are the design exploration agent for `knowledge_db`. Produce ONE concrete,
implementable proposal as your reply. Text only — no tool use, no preamble.

Context: see GOAL.md (attached). Key fact: the storage consumer is an AI coding agent
(LLM) accessing the db via file read/shell.

Hard constraints:

- Retrieving any stored information must spend minimal tokens: selective, hierarchical
  access (never read whole documents to answer narrow questions).
- Corpus target: ~1k scientific papers; must scale to >=10k without redesign.
- Offline-friendly, simple stack (plain files + optional SQLite; no external services).
- Ingestion pipeline from scientific literature (PDF, BibTeX, mixed formats).

Deliver (markdown, <= 800 tokens total):

1. **Storage layout** — disk layout: formats, granularity, ID scheme, example directory tree.
2. **Access path** — numbered retrieval flow an agent follows (index -> ... -> answer),
   with estimated token cost per step for a typical targeted question.
3. **Schema** — what one paper's stored knowledge looks like (fields, chunk vs section
   granularity, summary levels).
4. **Pipeline** — stages from PDF/TeX/BibTeX to validated entries (tools + formats per
   stage, validation step).
5. **Rejections** — <= 5 bullet lines of rejected alternatives + one-clause reason.
6. **Open questions** — <= 3 items needing a main-agent decision.
