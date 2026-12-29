#!/usr/bin/env python3
"""ingest.py — knowledge_db ingestion pipeline (brief B300).

Scans non-recursive incoming/ (skips _-dirs) for .pdf/.tex/.bib files:
  1 classify   .bib files are metadata side-cars for the other files in the run
  2 extract    PDF -> pdftotext if present else pypdf; TeX -> pandoc if present
               else raw text (full text, uncapped)
  3 enrich     <= 40k chars: one LLM call per paper (pi CLI) -> yaml block with
               meta/summaries; > 40k chars: sliding windows (40k chars, 15k
               overlap, D007-P2), one call per window; window 0 carries
               meta/tldr/abstract/type, later windows glosses only;
               > 200k chars (book-class, D007 amended): a deterministic
               skeleton (all headings + first snippet chars per section body)
               is windowed instead of the full text
  4 structure  db/papers/<year>/<bibkey>/{meta.yaml,summary.md,full.md},
               raw source archived to db/raw/<bibkey>/
  5 validate   scripts/validate.py --all; failing new entries -> incoming/_failed/

Does NOT touch db/catalog.sqlite (rebuild/embed is another agent's job).

Usage: python3 scripts/ingest.py [--selftest]
"""
import bisect
import difflib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from datetime import date

TODAY = date.today()
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if (REPO / ".deps").is_dir():
    sys.path.insert(0, str(REPO / ".deps"))  # legacy fallback (pypdf, PyYAML); prefer uv venv
sys.path.insert(0, str(Path(__file__).resolve().parent))

import split as splitmod  # noqa: E402  (deterministic heading engine, B400a)
import yaml  # noqa: E402

logging.getLogger("pypdf").setLevel(logging.ERROR)  # quiet per-page warnings

INCOMING = REPO / "incoming"
STAGING = INCOMING / "_staging"
FAILED = INCOMING / "_failed"
PAPERS = REPO / "db" / "papers"
RAW = REPO / "db" / "raw"
SUBJECTS = REPO / "db" / "subjects.yaml"

ID_RE = re.compile(r"^[a-z][a-z0-9]*[0-9]{2}-[a-z0-9-]+$")
MAX_CHARS = 40_000         # small-doc threshold = window size (D007-P2)
WINDOW_OVERLAP = 15_000    # sliding-window overlap (D007-P2)
SKELETON_THRESHOLD = 200_000   # above this: enrich a skeleton, not full text
SKELETON_SNIPPET = 2_000       # skeleton body chars per section (D007 amended)
SKELETON_MAX_WINDOWS = 10      # book-class window budget cap (B400c)
SKELETON_BUDGET = 260_000      # char budget that keeps windows <= cap
SKELETON_MIN_SNIPPET = 300     # floor for uniformly shrunk skeleton snippets
TYPE_VALUES = ("paper", "survey", "book")
ENRICH_CMD = ["pi", "-p", "--model", "z-ai/glm-5.3-flash", "--thinking", "low",
              "--no-session", "--no-tools", "--no-mcp", "--"]


def log(msg):
    print(f"[ingest] {msg}", flush=True)


def slugify(s):
    """Same rule as scripts/validate.py."""
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# ---------------------------------------------------------------- stage 1

def classify():
    files = sorted(p for p in INCOMING.iterdir()
                   if p.is_file() and p.suffix.lower() in (".pdf", ".tex", ".bib"))
    docs = [p for p in files if p.suffix.lower() != ".bib"]
    bibs = [p for p in files if p.suffix.lower() == ".bib"]
    return docs, bibs


# ---------------------------------------------------------------- stage 2

def extract(path):
    """Return full plain text (uncapped; > MAX_CHARS docs use windowed enrich)."""
    if path.suffix.lower() == ".pdf":
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            r = subprocess.run([pdftotext, "-layout", str(path), "-"],
                               capture_output=True, text=True, timeout=120)
            text = r.stdout if r.returncode == 0 else ""
        if not pdftotext or not text.strip():
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
    else:  # .tex
        pandoc = shutil.which("pandoc")
        if pandoc:
            r = subprocess.run([pandoc, "-f", "latex", "-t", "plain", str(path)],
                               capture_output=True, text=True, timeout=120)
            text = r.stdout if r.returncode == 0 else ""
        if not pandoc or not text.strip():
            text = path.read_text(errors="replace")
    if not text.strip():
        return None
    return text


# ---------------------------------------------------------------- stage 3

PROMPT_HEAD = """You are indexing a scientific paper for a retrieval database.
From the material below, produce the paper's metadata and 3-tier summary.

Return ONLY one fenced ```yaml code block (no prose before or after it) with
exactly this structure:

```yaml
meta:
  title: <full paper title>
  authors: [<list of author names, "First Last">]
  year: <publication year, integer>
  venue: <journal or conference name>
  method: <one line: the approach used>
  dataset: <one line: datasets/benchmarks used>
  headline_result: <one line: the main result>
  keywords: [<3-8 lowercase hyphenated search terms>]
  subjects: [<1-3 paths from the taxonomy below, EXACT strings>]
  type: <paper|survey|book>
tldr: <ONE sentence, <=40 tokens: what it does + headline result>
abstract: <100-150 tokens plain prose: problem, approach, contributions, numbers>
slug: <3-5 hyphenated lowercase words from the title>
glosses:
  - anchor: <slug of a top-level section heading in --- TEXT --- below>
    text: <1-line gloss of that section, ~20 tokens>
```

Rules:
- `subjects` MUST be chosen verbatim from this taxonomy (path = components joined by /):
{subjects}
- `type`: one of paper|survey|book, judged from structure and scale (book =
  monograph/textbook with numbered chapters, survey = literature review of a
  field, else paper).
- `glosses` anchors: slugify the top-level section titles that actually appear in
  --- TEXT --- (lowercase, words joined by hyphens, non-alphanumerics collapsed).
  One gloss per top-level section, in order. Do not invent sections.
- If --- SECTION CANDIDATES --- is present, gloss ONLY those candidates whose
  section content is visible in --- TEXT ---; `anchor` MUST equal the listed
  slug exactly (skip the rest; never invent anchors).
- If --- BIBTeX --- is present, prefer its title/authors/year/venue values.
- Output nothing except the single yaml block.
"""

SUBJECT_PATHS = None  # filled in main()


def build_prompt(text, bib_text, candidates=None):
    subjects = "\n".join(f"  - {p}" for p in SUBJECT_PATHS)
    head = PROMPT_HEAD.replace("{subjects}", subjects)
    parts = [head]
    if bib_text:
        parts.append("--- BIBTEX ---\n" + bib_text.strip())
    if candidates:
        parts.append("--- SECTION CANDIDATES (anchor-slug = title) ---\n"
                     + "\n".join(f"- {a} = {t}" for a, t in candidates))
    parts.append("--- TEXT ---\n" + (text or "").strip())
    return "\n\n".join(parts) + "\n"


WINDOW_PROMPT = """You are indexing ONE sliding window of a long scientific document.

Candidate section headings of the full document (anchor-slug = title) assigned
to this window:
{candidates}

Return ONLY one fenced ```yaml code block (no prose before or after it):

```yaml
glosses:
  - anchor: <anchor-slug from the candidate list, EXACTLY as given>
    text: <1-line gloss of that section based on this window, ~20 tokens>
```

Rules:
- Gloss ONLY candidates whose heading or body content is actually visible in
  --- TEXT --- below; one gloss per candidate, in order of appearance.
- `anchor` MUST equal the candidate slug exactly as listed. Never invent anchors.
- If no candidate section is visible in this window, return `glosses: []`.
- Output nothing except the single yaml block.

--- TEXT ---
{text}
"""


def build_window_prompt(text, candidates):
    cands = "\n".join(f"- {a} = {t}" for a, t in candidates) or "- (none)"
    return WINDOW_PROMPT.replace("{candidates}", cands).replace("{text}", text.strip())


def norm_sections(sections):
    """ONE boundary normalizing section records to dicts with keys anchor,
    title, heading_line, line_start, line_end (B400c).

    Accepts split.py's dict shape (authoritative producer) plus tuple shapes:
    (anchor, title, line_start, line_end), rows()-style (anchor, line_start,
    line_end), and legacy [title, body_lines] pairs (no offsets -> those
    sections stay heading-less and are skipped as gloss candidates)."""
    out = []
    for s in sections:
        if isinstance(s, dict):
            t = coerce_str(s.get("title"))
            out.append({"anchor": coerce_str(s.get("anchor")) or slugify(t)
                        or "section",
                        "title": t,
                        "heading_line": s.get("heading_line"),
                        "line_start": s.get("line_start"),
                        "line_end": s.get("line_end")})
        elif isinstance(s, (list, tuple)) and len(s) >= 4:
            a, t, ls, le = s[0], s[1], s[2], s[3]
            out.append({"anchor": coerce_str(a) or slugify(coerce_str(t))
                        or "section",
                        "title": coerce_str(t), "heading_line": ls,
                        "line_start": ls, "line_end": le})
        elif isinstance(s, (list, tuple)) and len(s) == 3:  # rows() shape
            a, ls, le = s
            out.append({"anchor": coerce_str(a) or "section",
                        "title": coerce_str(a).replace("-", " ").title(),
                        "heading_line": ls, "line_start": ls, "line_end": le})
        else:                     # legacy [title, body_lines]: offsets lost
            t = coerce_str(s[0]) if isinstance(s, (list, tuple)) and s \
                else coerce_str(s)
            out.append({"anchor": slugify(t) or "section", "title": t,
                        "heading_line": None, "line_start": None,
                        "line_end": None})
    return out


def build_skeleton(md_text, sections):
    """Deterministic skeleton for book-class docs (D007 amended, B400c):
    every section heading plus the first snippet chars of its body. Snippets
    start at SKELETON_SNIPPET chars and shrink uniformly when the section
    count would blow the SKELETON_MAX_WINDOWS budget. Returns (skeleton_text,
    skeleton_sections) with skeleton_sections from a fresh split of the
    skeleton, so candidate->window assignment works on skeleton offsets;
    gloss anchors equal the original section slugs (same titles, same order)."""
    secs = norm_sections(sections)
    snippet = min(SKELETON_SNIPPET,
                  max(SKELETON_MIN_SNIPPET,
                      SKELETON_BUDGET // max(1, len(secs)) - 40))
    lines = md_text.splitlines()
    parts = []
    for sec in secs:
        hl, ls = sec["heading_line"], sec["line_start"]
        le = sec["line_end"] if sec["line_end"] else len(lines)
        if hl:
            parts.append(lines[hl - 1].rstrip())
            body = lines[hl:le]            # same slice as split_sections()
        else:
            body = lines[(ls or 1) - 1:le]
        acc, snip = 0, []
        for ln in body:
            snip.append(ln)
            acc += len(ln) + 1
            if acc >= snippet:
                break
        text = "\n".join(snip).strip()[:snippet].strip()
        if hl and not text:
            text = "(no body text in this section)"
        parts.append(text)
        parts.append("")
    skel = "\n".join(parts).strip() + "\n"
    return skel, splitmod.split(skel)


def canonical_bibkey(path, raw_dir=None):
    """D007-P1 first-ingest-wins: if this basename is already archived in a
    db/raw/<bibkey>/ dir, reuse the OLDEST such dir's bibkey (immutability:
    the first successful ingest fixes the id; later re-ingests must not
    re-derive a different slug). Returns None when the file is new."""
    raw_dir = raw_dir or RAW
    if not raw_dir.is_dir():
        return None
    matches = [d for d in raw_dir.iterdir()
               if d.is_dir() and (d / path.name).is_file()]
    if not matches:
        return None
    matches.sort(key=lambda d: (d.stat().st_mtime, d.name))
    return matches[0].name


def pin_year_to_key(meta, bibkey):
    """D007-P1: a reused id is immutable, and validator check (c) ties its
    embedded YY to meta year -> pin the year to the canonical key's digits.
    Century: 19xx vs 20xx, whichever is closest to the LLM-derived year
    (pre-2000 papers like jerrum86 must stay 1986, not 2086)."""
    m = re.search(r"(\d{2})-", bibkey)
    if m:
        yy = int(m.group(1))
        ref = meta.get("year")
        ref = ref if isinstance(ref, int) else TODAY.year
        y = min((1900 + yy, 2000 + yy), key=lambda c: abs(c - ref))
        if meta.get("year") != y:
            log(f"  canonical reuse: year {meta.get('year')} -> {y} "
                f"(id {bibkey} immutable, check c)")
            meta["year"] = y
    return meta.get("year")


def make_windows(text):
    """[(start, end)] char spans: MAX_CHARS window, WINDOW_OVERLAP overlap.

    Every char is covered; a later window always starts where the previous
    one's trailing overlap begins, so final windows stay >= overlap+1 chars.
    """
    n = len(text)
    if n <= MAX_CHARS:
        return [(0, n)]
    wins, s = [], 0
    while True:
        if n - s <= MAX_CHARS:
            wins.append((s, n))
            return wins
        wins.append((s, s + MAX_CHARS))
        s += MAX_CHARS - WINDOW_OVERLAP


def enrich_with_retry(prompt):
    """One enrich call + one retry (D007-P2 per-window failure policy)."""
    data = run_enrich(prompt)
    if data is None:
        log("  enrich failed; retrying once")
        data = run_enrich(prompt)
    return data


def parse_window_glosses(data, cand_anchors):
    """Window-N reply -> validated gloss list; None if the reply is unusable."""
    if not isinstance(data, dict):
        return None
    out = []
    for g in (data.get("glosses") or []):
        if isinstance(g, dict):
            a, t = slugify(coerce_str(g.get("anchor"))), coerce_str(g.get("text"))
            if a in cand_anchors and t:
                out.append({"anchor": a, "text": re.sub(r"\s+", " ", t)})
    return out


def windowed_enrich(md_text, sections, bib_entries, subjects_tree):
    """Sliding-window enrich for docs > MAX_CHARS chars (D007-P2, B400b/c).

    Sections are normalized ONCE at entry (norm_sections). Docs >
    SKELETON_THRESHOLD chars (book-class, D007 amended): a deterministic
    skeleton (build_skeleton) is windowed instead of the full text; gloss
    anchors equal the original section slugs, so wire_glosses maps them back.
    Window 0: full meta/tldr/abstract/slug/type + glosses for its candidates.
    Later windows: glosses only. Candidates (split.py section anchors) are
    assigned to the LAST window whose start <= their heading offset, so each
    anchor is glossed exactly once by a window containing its body. Merge:
    dedupe identical anchors, keep first. Window-0 failure -> None (caller
    moves the paper to _failed); later-window failure -> partial glosses+WARN.
    """
    secs = norm_sections(sections)
    if len(md_text) > SKELETON_THRESHOLD:      # book-class -> skeleton mode
        md_text, secs = build_skeleton(md_text, secs)
        skeleton = True
    else:
        skeleton = False
    wins = make_windows(md_text)
    if skeleton:
        log(f"  skeleton mode: {len(md_text)} chars, {len(wins)} windows")
    log(f"  windowed enrich: {len(wins)} window(s) over {len(md_text)} chars")
    offsets, acc = [], 0
    for line in md_text.splitlines():
        offsets.append(acc)
        acc += len(line) + 1
    starts = [s for s, _ in wins]
    cand_by_win = [[] for _ in wins]
    for sec in secs:
        if not sec["heading_line"]:
            continue
        if sec["heading_line"] - 1 >= len(offsets):
            continue
        o = offsets[sec["heading_line"] - 1]
        k = bisect.bisect_right(starts, o) - 1
        if 0 <= k < len(wins) and o < wins[k][1]:
            cand_by_win[k].append((sec["anchor"], sec["title"]))
    merged, meta = {}, None
    for wi, ((start, end), cands) in enumerate(zip(wins, cand_by_win)):
        wtext = md_text[start:end]
        cand_anchors = {a for a, _ in cands}
        if wi == 0:
            prompt = build_prompt(wtext, "\n\n".join(bib_entries), cands)
            data = enrich_with_retry(prompt)
            meta = validate_enriched(data, subjects_tree, bib_entries) \
                if data else None
            if meta is None:
                if isinstance(data, dict):
                    (STAGING / "last_reply.yaml").write_text(
                        yaml.safe_dump(data, allow_unicode=True, width=100))
                return None
            win_glosses = meta.pop("glosses")
            if cand_anchors:  # drop hallucinated anchors early
                win_glosses = [g for g in win_glosses
                               if g["anchor"] in cand_anchors]
        else:
            prompt = build_window_prompt(wtext, cands)
            data = enrich_with_retry(prompt)
            win_glosses = parse_window_glosses(data, cand_anchors) \
                if data else None
            if win_glosses is None:
                log(f"  WARN: window {wi}/{len(wins) - 1} enrich failed after "
                    f"retry; continuing with partial glosses")
        for g in win_glosses or []:  # dedupe identical anchors, keep first
            merged.setdefault(g["anchor"], g["text"])
    meta["glosses"] = [{"anchor": a, "text": t} for a, t in merged.items()]
    return meta


def run_enrich(prompt):
    STAGING.mkdir(parents=True, exist_ok=True)
    prompt_file = STAGING / "prompt.md"
    prompt_file.write_text(prompt)
    try:
        r = subprocess.run(ENRICH_CMD + [f"@{prompt_file.relative_to(REPO)}"],
                           capture_output=True, text=True, timeout=300, cwd=REPO)
    except (subprocess.TimeoutExpired, OSError) as e:
        log(f"  enrich failed: {type(e).__name__}")
        return None
    reply_file = STAGING / "last_reply.txt"
    reply_file.write_text(r.stdout or "")
    if r.stderr.strip():
        (STAGING / "last_reply.err").write_text(r.stderr)
    if r.returncode != 0:
        log(f"  enrich failed: pi exit {r.returncode}")
        return None
    data = parse_yaml_block(r.stdout)
    if data is None:
        log("  enrich reply had no parseable yaml block (saved to "
            "incoming/_staging/last_reply.txt)")
    return data


UNQUOTED_VALUE = re.compile(r"^(\s*(?:- )?[A-Za-z_][\w-]*:\s*)(\S.*)$")
NO_QUOTE_PREFIX = tuple("\"'[{|>&#")


def repair_yaml(block):
    """Quote unquoted scalar values containing ': ' (common LLM yaml slip)."""
    out = []
    for line in block.splitlines():
        m = UNQUOTED_VALUE.match(line)
        if m and not m.group(2).startswith(NO_QUOTE_PREFIX) and ": " in m.group(2):
            val = m.group(2).replace('"', '\\"')
            line = f'{m.group(1)}"{val}"'
        out.append(line)
    return "\n".join(out)


def parse_yaml_block(reply):
    blocks = re.findall(r"```(?:yaml)?\s*\n(.*?)```", reply, flags=re.S)
    for block in reversed(blocks):  # prefer last block
        for cand in (block, repair_yaml(block)):
            try:
                data = yaml.safe_load(cand)
            except yaml.YAMLError:
                continue
            if isinstance(data, dict):
                return data
    return None


def coerce_str(v):
    return v.strip() if isinstance(v, str) else ""


def coerce_list(v):
    if isinstance(v, str):
        v = v.split(",")
    if not isinstance(v, list):
        return []
    return [coerce_str(x) for x in v if coerce_str(x)]


def bib_meta(entries, title):
    """Best-matching bib entry's metadata, for filling LLM gaps."""
    entry = best_bib_entry(entries, title) if title else \
        (entries[0] if entries else None)
    if not entry:
        return {}
    authors = []
    for a in bib_field(entry, "author").split(" and "):
        a = a.strip()
        if "," in a:  # "Chen, Maria" -> "Maria Chen"
            last, first = a.split(",", 1)
            a = f"{first.strip()} {last.strip()}"
        if a:
            authors.append(a)
    return {"title": bib_field(entry, "title"),
            "authors": authors,
            "year": bib_field(entry, "year"),
            "venue": bib_field(entry, "journal") or bib_field(entry, "booktitle")}


def validate_enriched(data, subjects_tree, bib_entries=()):
    """Normalize/verify the LLM yaml; return dict or None (=> enrich failure)."""
    if not isinstance(data, dict):
        return None
    meta = data.get("meta")
    if not isinstance(meta, dict):
        return None
    out = {}
    for k in ("title", "venue", "method", "dataset", "headline_result"):
        out[k] = coerce_str(meta.get(k))
    out["authors"] = coerce_list(meta.get("authors"))
    out["keywords"] = [re.sub(r"[^a-z0-9-]+", "-", k.lower()).strip("-")
                       for k in coerce_list(meta.get("keywords"))]
    out["keywords"] = [k for k in out["keywords"] if k]
    year = meta.get("year")
    try:
        out["year"] = int(str(year).strip())
    except (ValueError, TypeError, AttributeError):
        out["year"] = None
    # fill gaps from the bib side-car (its metadata is authoritative)
    if not out["authors"] or out["year"] is None or \
            any(not out[f] for f in ("title", "venue")):
        bm = bib_meta(bib_entries, out["title"])
        for f in ("title", "venue"):
            out[f] = out[f] or bm.get(f, "")
        out["authors"] = out["authors"] or bm.get("authors", [])
        if out["year"] is None:
            try:
                out["year"] = int(bm.get("year", ""))
            except (ValueError, TypeError):
                pass
    if out["year"] is None or not all(out[f] for f in
                                      ("title", "venue", "method", "dataset",
                                       "headline_result", "authors")):
        return None
    # subjects: keep only valid paths; need >=1 (invalid -> warn + drop)
    subjects = [s.strip().strip("/") for s in coerce_list(meta.get("subjects"))]
    valid = []
    for s in subjects:
        if resolve_path(subjects_tree, s):
            valid.append(s)
        else:
            log(f"  subject path '{s}' not in taxonomy -> dropped")
    if not valid:
        return None
    out["subjects"] = valid
    t = coerce_str(meta.get("type")).lower()
    out["type"] = t if t in TYPE_VALUES else "paper"
    for k in ("tldr", "abstract"):
        out[k] = coerce_str(data.get(k))
    slug = slugify(coerce_str(data.get("slug")))
    if not slug:
        slug = slugify(" ".join(out["title"].split()[:5])) or "paper"
    out["slug"] = slug
    glosses = []
    for g in (data.get("glosses") or []):
        if isinstance(g, dict):
            a, t = slugify(coerce_str(g.get("anchor"))), coerce_str(g.get("text"))
            if a and t:
                glosses.append({"anchor": a, "text": re.sub(r"\s+", " ", t)})
    if not out["tldr"] or not out["abstract"] or not glosses:
        return None
    out["glosses"] = glosses
    return out


def resolve_path(tree, path):
    node = tree
    for part in path.split("/"):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def flatten_subjects(tree, prefix=""):
    out = []
    for k, v in tree.items():
        p = f"{prefix}/{k}" if prefix else k
        out.append(p)
        if isinstance(v, dict):
            out += flatten_subjects(v, p)
    return out


# ---------------------------------------------------------------- bib side-car

def parse_bib(path):
    """Minimal parser: return list of raw entry strings (from '@' to next '@')."""
    text = path.read_text(errors="replace")
    entries = []
    for m in re.finditer(r"(?ms)^@", text):
        start = m.start()
        nxt = text.find("\n@", start + 1)
        end = nxt + 1 if nxt != -1 else len(text)
        entries.append(text[start:end].strip())
    return entries


def bib_field(entry, name):
    m = re.search(rf"(?im)^\s*{name}\s*=\s*(\{{|\")(.+?)(\}}|\")\s*,?\s*$", entry)
    if not m:
        return ""
    v = re.sub(r"[{}]", "", m.group(2))
    return re.sub(r"\s+", " ", v).strip()


def best_bib_entry(entries, title):
    """Entry whose title best matches; None if none is close."""
    norm = re.sub(r"\s+", " ", title.strip().lower())
    best, score = None, 0.0
    for e in entries:
        bt = re.sub(r"\s+", " ", bib_field(e, "title").lower())
        if not bt:
            continue
        s = difflib.SequenceMatcher(None, norm, bt).ratio()
        if s > score:
            best, score = e, s
    return best if score >= 0.5 else None


def synth_bibtex(bibkey, meta):
    authors = " and ".join(meta["authors"])
    return (f"@misc{{{bibkey},\n"
            f"  title  = {{{meta['title']}}},\n"
            f"  author = {{{authors}}},\n"
            f"  year   = {{{meta['year']}}},\n"
            f"  venue  = {{{meta['venue']}}}\n"
            f"}}\n")


# ---------------------------------------------------------------- stage 4

def make_bibkey(meta, taken):
    """{slug(lastname)}{yy}-{slug}; must satisfy ID_RE (validate.py check c)."""
    first = meta["authors"][0]
    last = first.split(",")[0] if "," in first else first.split()[-1]
    last = slugify(last)
    last = re.sub(r"^[0-9-]+", "", last)   # id must start with a letter
    last = re.sub(r"[0-9-]+$", "", last)   # trailing digits break check (c)
    last = last or "anon"
    yy = f"{meta['year'] % 100:02d}"
    tslug = meta["slug"] or "paper"
    key = f"{last}{yy}-{tslug}"
    if not ID_RE.match(key):
        key = f"anon{yy}-{tslug}"
    key, n = key, 2
    while key in taken:
        key = f"{base_of(key)}-{n}"
        n += 1
    return key


def base_of(key):
    m = re.match(r"^(.*?)(?:-\d+)$", key)
    return m.group(1) if m else key


def existing_titles_years():
    """{(norm title, year)} and {id} already in db/papers/."""
    titles, ids = set(), set()
    for meta_path in PAPERS.glob("*/*/meta.yaml"):
        try:
            meta = yaml.safe_load(meta_path.read_text())
        except yaml.YAMLError:
            continue
        if isinstance(meta, dict) and isinstance(meta.get("year"), int) \
                and isinstance(meta.get("title"), str):
            titles.add((re.sub(r"\s+", " ", meta["title"]).strip().lower(),
                        meta["year"]))
        if isinstance(meta, dict) and isinstance(meta.get("id"), str):
            ids.add(meta["id"])
    return titles, ids


def tex_to_markdown(text):
    r"""TeX pre-processing for split.py: preamble out, \title -> doc title,
    abstract environment -> '## Abstract' block, \section/\subsection
    -> '##'/'###' markdown headings (tex_stripped)."""
    def tex_strip(s):
        for _ in range(3):
            s = re.sub(r"\\[a-zA-Z]+\{([^{}]*)\}", r"\1", s)
        return s.replace("\\", "").replace("{", "").replace("}", "").strip()

    doc_title = None
    m = re.search(r"\\title\*?\{(.+)\}", text)
    if m:
        doc_title = tex_strip(m.group(1))
    m = re.search(r"(?s)\\begin\{abstract\}(.*?)\\end\{abstract\}", text)
    if m:
        text = text.replace(m.group(0),
                            "\n## Abstract\n\n" + m.group(1).strip() + "\n")
    keep = []
    for line in text.splitlines():
        if re.match(r"\s*\\(documentclass|usepackage|title|author|date|maketitle)\b", line) \
                or re.match(r"\s*\\(begin|end)\{document\}", line):
            continue
        m = re.match(r"\s*\\(section|subsection)\*?\{(.+)\}\s*$", line)
        if m:
            tag = "##" if m.group(1) == "section" else "###"
            keep.append(f"{tag} {tex_strip(m.group(2))}")
            continue
        keep.append(line)
    return doc_title, "\n".join(keep)


def split_sections(text, is_tex):
    """Heading detection via scripts/split.py (brief B400a, B400c).

    Returns (sections, sec_dicts, doc_title, md_text): legacy structure-stage
    shape ([title, body_lines], ...) plus the raw split.py section dicts
    (offset-bearing; consumed by windowed_enrich via norm_sections), the doc
    title, and the heading-ready text (after TeX preprocessing) that the
    sections and enrich windows refer to. Body lines come from split.py's
    1-based spans (heading line excluded)."""
    doc_title = None
    if is_tex:
        doc_title, text = tex_to_markdown(text)
    secs = splitmod.split(text)
    lines = text.splitlines()
    sections = []
    for sec in secs:
        h = sec["heading_line"]
        body = lines[h:sec["line_end"]] if h \
            else lines[sec["line_start"] - 1:sec["line_end"]]
        sections.append([sec["title"], body])
    return sections, secs, doc_title, text


def wire_glosses(sections, glosses):
    """Map gloss anchors onto section titles; return (sections, glosses).

    Exact slug match first, then 1:1 by order if counts match, then fuzzy.
    Unmappable glosses are dropped; unmapped sections keep their titles.
    If nothing maps, deterministic fallback: gloss = first sentence per section.
    """
    slugs = [slugify(t) for t, _ in sections]
    claimed, out, used = set(), [], set()  # claimed/used: section/gloss indices

    def claim(i, gi, text):
        if i in claimed or gi in used:
            return False
        claimed.add(i)
        used.add(gi)
        out.append({"anchor": slugs[i], "text": text})  # anchor := section slug
        return True

    for gi, g in enumerate(glosses):  # 1) exact slug match
        if g["anchor"] in slugs:
            claim(slugs.index(g["anchor"]), gi, g["text"])
    if not out and len(glosses) == len(sections):  # 2) 1:1 by order
        for gi, g in enumerate(glosses):
            claim(gi, gi, g["text"])
    if not out:  # 3) fuzzy, best score first
        cand = [(difflib.SequenceMatcher(None, g["anchor"], s).ratio(), i, gi)
                for i, s in enumerate(slugs) for gi, g in enumerate(glosses)]
        # sort by (score, -i) only: never fall through to comparing dicts
        for score, i, gi in sorted(cand, key=lambda t: (t[0], -t[1]),
                                   reverse=True):
            if score >= 0.45:
                claim(i, gi, glosses[gi]["text"])
    for gi, g in enumerate(glosses):  # unmapped glosses: warn + drop
        if gi not in used:
            log(f"  gloss anchor '{g['anchor']}' unmatched -> gloss dropped")
    if out:  # retitle claimed sections so heading slug == anchor
        for g in out:
            if g["anchor"] in slugs:  # defensive: never let .index() crash
                i = slugs.index(g["anchor"])
                sections[i][0] = g["anchor"].replace("-", " ").title()
    else:  # deterministic fallback glosses
        for (title, body), s in zip(sections, slugs):
            body_text = " ".join(l.strip() for l in body if l.strip())
            first = re.split(r"(?<=[.!?])\s", body_text)[0][:150]
            out.append({"anchor": s, "text": first or title})
    return sections, out


def build_full_md(sections, doc_title):
    lines = []
    if doc_title:
        lines += [f"# {doc_title}", ""]
    for title, body in sections:
        lines += [f"## {title}", ""]
        lines += [l.rstrip() for l in body]
        while lines and not lines[-1]:
            lines.pop()
        lines += ["", ""]
    return "\n".join(lines).rstrip() + "\n"


def build_summary_md(meta):
    glosses = "\n".join(f"- {g['anchor']}: {g['text']}" for g in meta["glosses"])
    return (f"# Summary: {meta['title']}\n\n"
            f"## TLDR\n{meta['tldr']}\n\n"
            f"## Abstract\n{meta['abstract']}\n\n"
            f"## Glosses\n{glosses}\n")


class MetaDumper(yaml.SafeDumper):
    pass


def _repr_str(dumper, s):
    style = "|" if "\n" in s else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", s, style=style)


MetaDumper.add_representer(str, _repr_str)


def build_meta_yaml(bibkey, meta, bibtex):
    doc = {"id": bibkey, "type": meta["type"], "title": meta["title"],
           "authors": meta["authors"],
           "year": meta["year"], "venue": meta["venue"], "bibtex": bibtex,
           "keywords": meta["keywords"], "method": meta["method"],
           "dataset": meta["dataset"], "headline_result": meta["headline_result"],
           "subjects": meta["subjects"]}
    return yaml.dump(doc, Dumper=MetaDumper, sort_keys=False,
                     allow_unicode=True, width=100, indent=2)


# ---------------------------------------------------------------- failure moves

def move_to_failed(src, name):
    FAILED.mkdir(parents=True, exist_ok=True)
    dst, n = FAILED / name, 2
    while dst.exists():
        dst = FAILED / f"{name}-{n}"
        n += 1
    shutil.move(str(src), str(dst))
    return dst


# ---------------------------------------------------------------- main

def process(path, bib_entries, subjects_tree, taken_ids, taken_ty):
    log(f"processing {path.name}")
    text = extract(path)                                     # stage 2
    if text is None:
        log("  extract produced no text -> incoming/_failed/")
        move_to_failed(path, path.name)
        return None
    is_tex = path.suffix.lower() == ".tex"

    sections, sec_dicts, doc_title, md_text = split_sections(text, is_tex)

    if len(md_text) > MAX_CHARS:                                     # stage 3
        meta = windowed_enrich(md_text, sec_dicts, bib_entries, subjects_tree)
        if meta is None:
            log("  window-0 enrich unusable after retry -> incoming/_failed/")
            move_to_failed(path, path.name)
            return None
    else:
        prompt = build_prompt(md_text, "\n\n".join(bib_entries))
        data = enrich_with_retry(prompt)
        meta = validate_enriched(data, subjects_tree, bib_entries) if data else None
        if meta is None:
            log("  enrich unusable after retry -> incoming/_failed/")
            if isinstance(data, dict):
                (STAGING / "last_reply.yaml").write_text(
                    yaml.safe_dump(data, allow_unicode=True, width=100))
            move_to_failed(path, path.name)
            return None

    norm = re.sub(r"\s+", " ", meta["title"]).strip().lower()         # stage 4
    if (norm, meta["year"]) in taken_ty:
        log("  duplicate (title, year) in db/papers -> incoming/_failed/, skipping")
        move_to_failed(path, path.name)
        return None

    canon = canonical_bibkey(path)              # D007-P1: first ingest wins
    if canon:
        log(f"  canonical id reuse: {path.name} -> db/raw/{canon}/")
        pin_year_to_key(meta, canon)
        bibkey = canon
    else:
        bibkey = make_bibkey(meta, taken_ids)
    taken_ids.add(bibkey)
    taken_ty.add((norm, meta["year"]))
    entry = PAPERS / str(meta["year"]) / bibkey

    entry_raw = best_bib_entry(bib_entries, meta["title"])
    bibtex = entry_raw.strip() if entry_raw else synth_bibtex(bibkey, meta)

    sections, glosses = wire_glosses(sections, meta["glosses"])
    meta["glosses"] = glosses

    entry.mkdir(parents=True, exist_ok=True)
    (entry / "meta.yaml").write_text(build_meta_yaml(bibkey, meta, bibtex))
    (entry / "summary.md").write_text(build_summary_md(meta))
    (entry / "full.md").write_text(build_full_md(sections, doc_title or meta["title"]))

    raw_dir = RAW / bibkey                                            # raw archive
    raw_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(raw_dir / path.name))
    log(f"  built db/papers/{meta['year']}/{bibkey}/ (raw -> db/raw/{bibkey}/)")
    return entry


def run_validate():
    env = dict(os.environ)
    if (REPO / ".deps").is_dir():
        env["PYTHONPATH"] = str(REPO / ".deps")
    r = subprocess.run([sys.executable, "scripts/validate.py", "--all"],
                       capture_output=True, text=True, cwd=REPO, env=env)
    return r.returncode, r.stdout + r.stderr


def main(argv):
    if "--selftest" in argv:
        return selftest()
    global SUBJECT_PATHS
    subjects_tree = yaml.safe_load(SUBJECTS.read_text())
    SUBJECT_PATHS = flatten_subjects(subjects_tree)

    docs, bibs = classify()                                           # stage 1
    if not docs:
        if bibs:
            log("only .bib file(s) found; .bib is a metadata side-car — "
                "nothing to ingest. Skipping (no standalone .bib ingestion).")
        else:
            log("nothing to ingest in incoming/")
        return 0
    bib_entries = [e for p in bibs for e in parse_bib(p)]
    log(f"{len(docs)} document(s), {len(bibs)} .bib side-car(s), "
        f"{len(bib_entries)} bib entries")

    taken_ty, taken_ids = existing_titles_years()  # fn returns (titles, ids)
    built = []
    for path in docs:
        try:
            entry = process(path, bib_entries, subjects_tree, taken_ids, taken_ty)
        except Exception as e:  # keep pipeline going; stage is restartable
            log(f"  ERROR on {path.name}: {type(e).__name__}: {e}")
            for ln in traceback.format_exc().rstrip().splitlines():
                log(f"    {ln}")
            try:
                move_to_failed(path, path.name)
            except OSError:
                pass
            continue
        if entry:
            built.append(entry)

    if built:
        raw_dir = RAW / built[0].name  # side-car bibs archived with first entry
        for bib in bibs:
            if bib.exists():
                raw_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(bib), str(raw_dir / bib.name))
                log(f"archived side-car {bib.name} -> db/raw/{built[0].name}/")

    if built:                                                         # stage 5
        rc, out = run_validate()
        failed = {m.group(2) for m in
                  (re.match(r"FAIL (\w+) (\S+)", line) for line in out.splitlines())
                  if m}
        moved = []
        for entry in built:
            if entry.name in failed:
                moved.append(move_to_failed(entry, entry.name))
                log(f"  validation FAIL -> {entry.name} moved to incoming/_failed/")
        if moved:
            rc, out = run_validate()
        print(out.rstrip())
    else:
        log("no entries built; skipping validate run")
    return 0


# ---------------------------------------------------------------- selftest

def selftest():
    """Unit-style check of deterministic stages (no LLM, no network)."""
    fixtures = REPO / "tests" / "fixtures"
    tex = (fixtures / "sample_paper.tex").read_text()
    bibs = parse_bib(fixtures / "refs.bib")
    assert len(bibs) == 2, f"bib parse: {len(bibs)} entries"
    assert "sparrow" in bib_field(bibs[0], "title").lower()

    sections, sec_dicts, doc_title, md = split_sections(tex, is_tex=True)
    titles = [t for t, _ in sections]
    assert doc_title and "Sparrow" in doc_title, doc_title
    assert titles == ["Introduction", "Method", "Results", "Conclusion"], titles
    assert len(sec_dicts) == len(sections) and sec_dicts[0]["anchor"] \
        == "introduction" and sec_dicts[0]["heading_line"] > 0, sec_dicts[0]

    glosses = [{"anchor": slugify(t), "text": "g"} for t in titles]
    sections, wired = wire_glosses(sections, glosses)
    assert [g["anchor"] for g in wired] == ["introduction", "method",
                                            "results", "conclusion"]
    full = build_full_md(sections, doc_title)
    md_slugs = {slugify(m.group(1)) for m in
                re.finditer(r"^## (.+)$", full, re.M)}
    assert {g["anchor"] for g in wired} <= md_slugs, md_slugs

    # regression B310: equal (score, section) ties must not compare gloss dicts
    tie_secs = [["Introduction", ["i."]], ["Method", ["m."]],
                ["Results", ["r."]]]
    tie_secs, wired_tie = wire_glosses(
        tie_secs, [{"anchor": "methd", "text": "a"},
                   {"anchor": "methx", "text": "b"}])
    assert wired_tie and all(g["anchor"] in {slugify(t) for t, _ in tie_secs}
                             for g in wired_tie), wired_tie
    # regression B310: fuzzy-only anchor must wire to a real section slug
    fz_secs = [["Quantum Reinforcement Learning", ["q."]],
               ["Conclusion", ["c."]]]
    _, wired_fz = wire_glosses(
        fz_secs, [{"anchor": "quantum-reinforcement-learning-algorithms",
                   "text": "g"}])
    assert wired_fz[0]["anchor"] == "quantum-reinforcement-learning", wired_fz
    # regression B310: heading-less text must yield mutable [title, body] lists
    flat_secs, _, _, _ = split_sections("Just a paragraph of plain text.\nAnother line.\n",
                                        is_tex=False)
    assert flat_secs and all(isinstance(s, list) for s in flat_secs), flat_secs

    meta = {"title": "Scaled Attention Is All You Need", "authors": ["Jane Doe"],
            "year": 2024, "venue": "V", "method": "m", "dataset": "d",
            "headline_result": "r", "keywords": ["attention"],
            "subjects": ["cs/ai/ml"], "tldr": "t", "abstract": "a",
            "slug": "scaled-attention-all-you-need", "type": "survey",
            "glosses": wired}
    key = make_bibkey(meta, {"doe24-scaled-attention-all-you-need"})
    assert key == "doe24-scaled-attention-all-you-need-2" and ID_RE.match(key), key
    assert make_bibkey({**meta, "authors": ["Ada 9Lives"]}, set()) \
        == "lives24-scaled-attention-all-you-need"

    yaml_out = build_meta_yaml(key, meta, synth_bibtex(key, meta))
    parsed = yaml.safe_load(yaml_out)
    assert parsed["id"] == key and parsed["bibtex"].startswith("@") \
        and "title" in parsed["bibtex"] and parsed["year"] == 2024 \
        and parsed["type"] == "survey", parsed

    # B400b: windows cover the text with the configured overlap
    big = "x" * (MAX_CHARS + 30_000)
    wins = make_windows(big)
    assert wins[0] == (0, MAX_CHARS) and wins[-1][1] == len(big), wins
    for (_, e1), (s2, _) in zip(wins, wins[1:]):
        assert e1 - s2 == WINDOW_OVERLAP, (e1, s2)
    assert all(e1 - s1 <= MAX_CHARS for s1, e1 in wins), wins
    assert make_windows("short") == [(0, 5)]

    # B400b: window gloss parsing filters to candidate anchors
    pg = parse_window_glosses(
        {"glosses": [{"anchor": "Intro", "text": "a"},
                     {"anchor": "bogus", "text": "b"},
                     {"anchor": "intro", "text": ""}]},
        {"intro"})
    assert pg == [{"anchor": "intro", "text": "a"}], pg
    assert parse_window_glosses(None, {"intro"}) is None
    assert parse_window_glosses({"glosses": []}, {"intro"}) == []
    summ = build_summary_md(meta)
    assert "## TLDR" in summ and "## Glosses" in summ

    # B400c: section-shape normalization happens at ONE boundary
    ns = norm_sections([
        {"anchor": "intro", "title": "Introduction", "heading_line": 3,
         "line_start": 3, "line_end": 9, "chunks": None},
        ("1-methods", "1 Methods", 10, 20),
        ("refs", 21, 30),                 # rows()-style 3-tuple
        ["Legacy Title", ["body"]],       # legacy [title, body]: no offsets
    ])
    assert [s["anchor"] for s in ns] == ["intro", "1-methods", "refs",
                                         "legacy-title"], ns
    assert [s["heading_line"] for s in ns] == [3, 10, 21, None], ns
    assert ns[1]["line_end"] == 20 and ns[2]["line_start"] == 21, ns

    # B400c: skeleton mode keeps the book-class window budget
    many = "\n".join(f"## Chapter {k} Survey Topics\n\n" + "word " * 600
                     for k in range(400))
    skel, skel_secs = build_skeleton(many, splitmod.split(many))
    assert len(make_windows(skel)) <= SKELETON_MAX_WINDOWS, len(skel)
    assert "## Chapter 0 Survey Topics" in skel and len(skel) < len(many)
    assert len(skel_secs) >= 300, len(skel_secs)   # headings survive re-split
    small = "# Title\n\n## Alpha\n\n" + "alpha body sentence. " * 30 + \
        "\n\n## Beta\n\n## Gamma\n\ngamma body line.\n"
    skel2, skel2_secs = build_skeleton(small, splitmod.split(small))
    assert "## Alpha" in skel2 and "alpha body sentence." in skel2
    assert "(no body text in this section)" in skel2   # empty Beta body
    assert [s["anchor"] for s in skel2_secs] == ["title", "alpha", "beta",
                                                 "gamma"], skel2_secs

    # B400c: canonical id reuse (D007 first-ingest-wins) + year pinning
    with tempfile.TemporaryDirectory(dir=REPO) as tmp:
        raw = Path(tmp) / "raw"
        old = raw / "sutton18-reinforcement-learning-introduction"
        old.mkdir(parents=True)
        (old / "RLbook2020.pdf").write_text("x")
        newer = raw / "sutton18-reinforcement-learning-introduction-2"
        newer.mkdir()
        (newer / "RLbook2020.pdf").write_text("y")
        mt = old.stat().st_mtime
        os.utime(newer, (mt + 9999, mt + 9999))   # newer stray dir
        assert canonical_bibkey(Path("RLbook2020.pdf"), raw_dir=raw) \
            == "sutton18-reinforcement-learning-introduction"
        assert canonical_bibkey(Path("other.pdf"), raw_dir=raw) is None
    assert pin_year_to_key({"year": 2020},
                           "sutton18-reinforcement-learning-introduction") == 2018
    assert pin_year_to_key({"year": 2018},
                           "sutton18-reinforcement-learning-introduction") == 2018
    assert pin_year_to_key({"year": 2023},
                           "chen23-quantum-deep-recurrent-rl") == 2023
    assert pin_year_to_key({"year": 1986},
                           "jerrum86-random-generation-combinatorial-structures") == 1986
    assert pin_year_to_key({"year": None},
                           "chen23-quantum-deep-recurrent-rl") == 2023
    ok = parse_yaml_block("junk\n```yaml\nmeta: {title: T}\ntldr: x\n```")
    assert ok and ok["meta"]["title"] == "T"
    print("[selftest] all deterministic-stage checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
