#!/usr/bin/env python3
"""validate.py — validate knowledge_db paper entries.

Usage:
  python3 scripts/validate.py --all          # scan db/papers/*/*
  python3 scripts/validate.py <dir> [<dir>]  # validate specific paper dirs

Checks per entry (PASS/FAIL each, non-zero exit on any FAIL):
  a) meta.yaml parses; all fields present with correct types
  b) id == directory name; year field == <year> dir component
  c) id matches ^([a-z][a-z0-9]*)([0-9]{2})-([a-z0-9-]+)$; captured 2 digits
     == last two digits of year
  d) every subjects[] path exists in db/subjects.yaml
  e) ## TLDR present (non-empty) in summary.md; every gloss slug under
     ## Glosses matches one ## heading slug in full.md
  f) across scanned entries: no duplicate (title, year); no duplicate ids
  g) bibtex non-empty, contains 'title', starts with '@'
  h) optional meta 'type': if present, must be one of paper|survey|book
     (absence allowed; B400b/D007-P2)

Deps: python3 stdlib + PyYAML. No network.
"""
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
PAPERS = REPO / "db" / "papers"
SUBJECTS = REPO / "db" / "subjects.yaml"

ID_RE = re.compile(r"^([a-z][a-z0-9]*)([0-9]{2})-([a-z0-9-]+)$")
GLOSS_RE = re.compile(r"^- ([a-z0-9-]+): (\S.*)$")

STR_FIELDS = ["id", "title", "venue", "bibtex", "method", "dataset", "headline_result"]
LIST_FIELDS = ["authors", "keywords", "subjects"]


def fail(msgs, check, msg):
    msgs.append(f"FAIL {check}: {msg}")


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def headings(full_md):
    """Set of anchor slugs of all `## <title>` headings in full.md."""
    return {slugify(m.group(1)) for m in
            (re.match(r"^## (.+)$", line) for line in full_md.splitlines())
            if m}


def check_paper(d, subjects_tree, results):
    """Validate one paper dir; return (paper_id, title_norm, year) or None."""
    name = d.name
    msgs = []
    ok = True

    def status(check, cond, msg):
        nonlocal ok
        if cond:
            results.append(f"PASS {check} {name}")
        else:
            fail(msgs, check, msg)
            ok = False

    meta_path, summary_path, full_path = d / "meta.yaml", d / "summary.md", d / "full.md"
    meta = None
    if not meta_path.is_file():
        fail(msgs, "a", "meta.yaml missing")
    else:
        try:
            meta = yaml.safe_load(meta_path.read_text())
            if not isinstance(meta, dict):
                raise yaml.YAMLError("not a mapping")
        except yaml.YAMLError as e:
            fail(msgs, "a", f"meta.yaml unparseable: {e}")
        if isinstance(meta, dict):
            missing = [f for f in STR_FIELDS + LIST_FIELDS + ["year"] if f not in meta]
            if missing:
                fail(msgs, "a", f"missing fields: {', '.join(missing)}")
            else:
                bad = [f for f in STR_FIELDS if not isinstance(meta[f], str) or not meta[f].strip()]
                bad += [f for f in LIST_FIELDS
                        if not isinstance(meta[f], list) or not meta[f]
                        or not all(isinstance(x, str) and x.strip() for x in meta[f])]
                if not isinstance(meta["year"], int) or isinstance(meta["year"], bool):
                    bad.append("year")
                if bad:
                    fail(msgs, "a", f"bad type/empty: {', '.join(bad)}")
                else:
                    status("a", True, "")
    if not summary_path.is_file():
        fail(msgs, "e", "summary.md missing")
    if not full_path.is_file():
        fail(msgs, "e", "full.md missing")

    ident = year = title = None
    if isinstance(meta, dict):
        ident, year, title = meta.get("id"), meta.get("year"), meta.get("title")
        # b) id == dirname; year == <year> dir component
        if isinstance(ident, str) and isinstance(year, int):
            status("b", ident == name and d.parent.name == str(year),
                   f"id != dirname or year != {d.parent.name}")
            # c) id regex + 2 digits == last two of year
            m = ID_RE.match(ident)
            if not m:
                fail(msgs, "c", "id does not match required pattern")
            elif m.group(2) != f"{year % 100:02d}":
                fail(msgs, "c", "id year digits != last two digits of year")
            else:
                status("c", True, "")
        # d) subjects resolve
        if isinstance(meta.get("subjects"), list):
            unknown = [s for s in meta["subjects"] if not resolve(subjects_tree, s)]
            status("d", not unknown, f"unknown subject paths: {', '.join(unknown)}")

    # e) TLDR + gloss wiring
    if summary_path.is_file() and full_path.is_file():
        summary = summary_path.read_text()
        sections = re.split(r"^## (.+)$", summary, flags=re.M)[1:]
        blocks = dict(zip(sections[0::2], sections[1::2]))
        tldr = blocks.get("TLDR", "").strip()
        glosses = blocks.get("Glosses", "")
        ok_e = bool(tldr)
        if not ok_e:
            fail(msgs, "e", "## TLDR missing or empty")
        slugs = [m.group(1) for m in (GLOSS_RE.match(l) for l in glosses.splitlines()) if m]
        if not slugs:
            fail(msgs, "e", "no '- slug: gloss' lines under ## Glosses")
            ok_e = False
        else:
            hs = headings(full_path.read_text())
            unmatched = [s for s in slugs if s not in hs]
            if unmatched:
                fail(msgs, "e", f"gloss slugs not in full.md: {', '.join(unmatched)}")
                ok_e = False
        if ok_e:
            status("e", True, "")

    # g) bibtex sanity
    if isinstance(meta, dict) and isinstance(meta.get("bibtex"), str):
        bib = meta["bibtex"].strip()
        status("g", bib.startswith("@") and "title" in bib.lower(),
               "bibtex must start with '@' and contain 'title'")

    # h) optional meta.type: paper|survey|book (absence allowed -> PASS)
    if isinstance(meta, dict):
        t = meta.get("type")
        status("h", t is None or (isinstance(t, str) and t in ("paper", "survey", "book")),
               f"type must be one of paper|survey|book, got {t!r}")

    for msg in msgs:
        results.append(msg)
    ident_ok = isinstance(ident, str) and ID_RE.match(ident)
    if ok and ident_ok and isinstance(year, int) and isinstance(title, str):
        return ident, re.sub(r"\s+", " ", title).strip().lower(), year
    return None


def resolve(tree, path):
    node = tree
    for part in path.split("/"):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def main(argv):
    if argv[1:2] == ["--all"]:
        dirs = sorted(p for p in PAPERS.glob("*/*") if p.is_dir() and not p.name.startswith("_"))
        stray = [p.name for p in PAPERS.iterdir() if p.is_file() and p.name != "_template"]
        if stray:
            print(f"WARN: stray files in db/papers/: {', '.join(stray)}")
    elif argv[1:]:
        dirs = [Path(a) for a in argv[1:]]
    else:
        print(__doc__)
        return 2
    if not dirs:
        print("No paper entries found.")
        return 0
    tree = yaml.safe_load(SUBJECTS.read_text())
    results, seen_ids, seen_ty = [], {}, {}
    for d in dirs:
        got = check_paper(d, tree, results)
        if got:
            ident, tnorm, year = got
            if ident in seen_ids:
                results.append(f"FAIL f {ident}: duplicate id (also {seen_ids[ident]})")
            seen_ids[ident] = d.name
            if (tnorm, year) in seen_ty:
                results.append(f"FAIL f {ident}: duplicate (title, year) with {seen_ty[(tnorm, year)]}")
            seen_ty[(tnorm, year)] = ident
    print("\n".join(results))
    n_fail = sum(1 for r in results if r.startswith("FAIL"))
    print(f"--- {len(dirs)} entr{'y' if len(dirs)==1 else 'ies'}, "
          f"{len(results) - n_fail} PASS, {n_fail} FAIL")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
