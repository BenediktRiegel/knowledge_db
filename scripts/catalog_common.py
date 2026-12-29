#!/usr/bin/env python3
"""catalog_common.py — shared helpers for the knowledge_db search stack.

Importing this module prepends <repo>/.deps to sys.path BEFORE any third-party
import happens (PyYAML, fastembed, sqlite-vec live there).
"""
import re
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_DEPS = REPO / ".deps"
if _DEPS.is_dir() and str(_DEPS) not in sys.path:
    sys.path.insert(0, str(_DEPS))

import yaml  # noqa: E402  (resolved from .deps when present, else venv)

PAPERS_DIR = REPO / "db" / "papers"
CATALOG = REPO / "db" / "catalog.sqlite"
ALIASES = REPO / "db" / "aliases.yaml"
MODELS_DIR = REPO / "db" / "models"
MODEL_NAME = "BAAI/bge-small-en-v1.5"
MODEL_DIM = 384
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

GLOSS_RE = re.compile(r"^- ([a-z0-9-]+): (\S.*)$")


def paper_dirs():
    """Sorted paper dirs db/papers/<year>/<id>/, skipping _-prefixed dirs."""
    if not PAPERS_DIR.is_dir():
        return []
    return sorted(p for p in PAPERS_DIR.glob("*/*")
                  if p.is_dir() and not p.name.startswith("_"))


def parse_summary(text):
    """summary.md -> (tldr, glosses); glosses = [(anchor, gloss_text), ...]."""
    sections = re.split(r"^## (.+)$", text, flags=re.M)[1:]
    blocks = dict(zip(sections[0::2], sections[1::2]))
    tldr = blocks.get("TLDR", "").strip()
    glosses = [(m.group(1), m.group(2).strip())
               for m in (GLOSS_RE.match(l)
                         for l in blocks.get("Glosses", "").splitlines()) if m]
    return tldr, glosses


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def section_headings(text):
    """Set of anchor slugs of all `## <title>` headings."""
    return {slugify(m.group(1)) for m in
            (re.match(r"^## (.+)$", line) for line in text.splitlines()) if m}


def load_entry(d):
    """Parse one paper dir -> (entry dict, None) or (None, reason)."""
    meta_p, sum_p, full_p = d / "meta.yaml", d / "summary.md", d / "full.md"
    for p in (meta_p, sum_p, full_p):
        if not p.is_file():
            return None, f"{p.name} missing"
    try:
        meta = yaml.safe_load(meta_p.read_text())
    except yaml.YAMLError as e:
        return None, f"meta.yaml unparseable: {e}"
    if not isinstance(meta, dict):
        return None, "meta.yaml not a mapping"
    req_str = ["id", "title", "venue", "method", "dataset", "headline_result"]
    req_list = ["authors", "keywords", "subjects"]
    missing = [f for f in req_str + req_list + ["year"] if f not in meta]
    if missing:
        return None, "missing fields: " + ", ".join(missing)
    bad = [f for f in req_str if not isinstance(meta[f], str) or not meta[f].strip()]
    bad += [f for f in req_list if not isinstance(meta[f], list) or not meta[f]
            or not all(isinstance(x, str) and x.strip() for x in meta[f])]
    if not isinstance(meta["year"], int) or isinstance(meta["year"], bool):
        bad.append("year")
    if bad:
        return None, "bad type/empty: " + ", ".join(bad)
    tldr, glosses = parse_summary(sum_p.read_text())
    if not tldr:
        return None, "## TLDR missing or empty"
    if not glosses:
        return None, "no '- slug: gloss' lines under ## Glosses"
    heads = section_headings(full_p.read_text())
    bad_anchors = [a for a, _ in glosses if a not in heads]
    if bad_anchors:
        return None, "gloss anchors not in full.md: " + ", ".join(bad_anchors)
    ident = meta["id"].strip()
    if ident != d.name:
        return None, f"id {ident!r} != dirname {d.name!r}"
    return {
        "id": ident,
        "title": meta["title"].strip(),
        "year": meta["year"],
        "authors": meta["authors"],
        "venue": meta["venue"].strip(),
        "keywords": meta["keywords"],
        "method": meta["method"].strip(),
        "dataset": meta["dataset"].strip(),
        "headline_result": meta["headline_result"].strip(),
        "subjects": [s.strip() for s in meta["subjects"]],
        "tldr": tldr,
        "glosses": glosses,
        "path": str(d.relative_to(REPO)),
    }, None


def vec_loadable():
    try:
        import sqlite_vec
        return sqlite_vec.loadable_path() is not None
    except Exception:
        return False


def open_catalog(create=False, with_vec=True):
    """Open db/catalog.sqlite; load sqlite-vec if possible.

    Returns (con, vec_ok). vec_ok False -> extension unavailable (no vec use).
    """
    import sqlite3
    if create:
        CATALOG.parent.mkdir(parents=True, exist_ok=True)
    elif not CATALOG.is_file():
        raise SystemExit(f"error: {CATALOG} not found; run scripts/rebuild.py first")
    con = sqlite3.connect(CATALOG)
    vec_ok = False
    if with_vec:
        try:
            import sqlite_vec
            con.enable_load_extension(True)
            con.load_extension(sqlite_vec.loadable_path())
            con.enable_load_extension(False)
            vec_ok = True
        except Exception as e:
            print(f"note: sqlite-vec unavailable ({e}); proceeding without it",
                  file=sys.stderr)
    return con, vec_ok


def vec_blob(vec):
    return struct.pack(f"{len(vec)}f", *vec)


class Embedder:
    """Lazy fastembed wrapper; instantiate only when there is work to do."""

    def __init__(self):
        import os
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        from fastembed import TextEmbedding
        self._model = TextEmbedding(model_name=MODEL_NAME, cache_dir=str(MODELS_DIR),
                                    threads=4)

    def embed(self, texts):
        """list[str] -> list[list[float]]"""
        return [v.tolist() for v in self._model.embed(list(texts))]
