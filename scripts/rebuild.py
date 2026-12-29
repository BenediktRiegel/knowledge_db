#!/usr/bin/env python3
"""rebuild.py — scan db/papers/*/*/ and rebuild db/catalog.sqlite from scratch.

Usage:
  python3 scripts/rebuild.py [--no-vecs]

Creates:
  papers(id PK, title, year, authors, venue, keywords, method, dataset,
         headline_result, subjects, tldr, path)
  facets(subject, paper_id) + index
  sections(paper_id, anchor, line_start, line_end)   [from split.py]
  embed_progress(paper_id, kind, ts)
  fts_papers(id UNINDEXED, title, tldr, glosses, keywords, subjects)  [FTS5]
  vec_papers(vec float[384]) / vec_sections(paper_id, anchor, vec float[384])
      — only if sqlite-vec loads and --no-vecs is not given.

Invalid entries are skipped with a warning; nonzero exit if 0 valid entries.
"""
import argparse
import sqlite3
import sys


def meta_type(d):
    """meta.yaml 'type' (paper|survey|book); missing/invalid -> 'paper'."""
    try:
        meta = yaml.safe_load((d / "meta.yaml").read_text())
    except yaml.YAMLError:
        return "paper"
    t = meta.get("type") if isinstance(meta, dict) else None
    return t if t in ("paper", "survey", "book") else "paper"

import catalog_common as cc
import split as splitmod
import yaml  # noqa: E402  (after catalog_common so .deps is on sys.path)


def main(argv):
    ap = argparse.ArgumentParser(description="Rebuild db/catalog.sqlite from paper entries.")
    ap.add_argument("--no-vecs", action="store_true",
                    help="skip vector table creation")
    args = ap.parse_args(argv)

    entries, skipped = [], 0
    seen_ids = {}
    for d in cc.paper_dirs():
        e, err = cc.load_entry(d)
        if e is None:
            skipped += 1
            print(f"WARN skipping {d}: {err}", file=sys.stderr)
            continue
        if e["id"] in seen_ids:
            skipped += 1
            print(f"WARN skipping {d}: duplicate id (also {seen_ids[e['id']]})",
                  file=sys.stderr)
            continue
        seen_ids[e["id"]] = d.name
        entries.append(e)
    if not entries:
        print(f"error: 0 valid entries ({skipped} skipped)", file=sys.stderr)
        return 1

    for suffix in ("", "-wal", "-shm"):
        p = cc.CATALOG.with_name(cc.CATALOG.name + suffix)
        if p.exists():
            p.unlink()

    con = sqlite3.connect(cc.CATALOG)
    con.executescript("""
    CREATE TABLE papers(
      id TEXT PRIMARY KEY, type TEXT, title TEXT, year INTEGER, authors TEXT,
      venue TEXT, keywords TEXT, method TEXT, dataset TEXT, headline_result TEXT,
      subjects TEXT, tldr TEXT, path TEXT);
    CREATE TABLE facets(subject TEXT, paper_id TEXT);
    CREATE INDEX facets_subject ON facets(subject, paper_id);
    CREATE TABLE sections(paper_id TEXT, anchor TEXT,
                          line_start INTEGER, line_end INTEGER);
    CREATE INDEX sections_paper ON sections(paper_id, anchor);
    CREATE TABLE embed_progress(paper_id TEXT, kind TEXT, ts REAL,
                                PRIMARY KEY(paper_id, kind));
    CREATE VIRTUAL TABLE fts_papers USING fts5(
      id UNINDEXED, title, tldr, glosses, keywords, subjects);
    """)
    vec_created = False
    if not args.no_vecs:
        if cc.vec_loadable():
            import sqlite_vec
            con.enable_load_extension(True)
            con.load_extension(sqlite_vec.loadable_path())
            con.enable_load_extension(False)
            con.executescript(f"""
            CREATE VIRTUAL TABLE vec_papers USING vec0(
              vec float[{cc.MODEL_DIM}] distance_metric=cosine);
            CREATE VIRTUAL TABLE vec_sections USING vec0(
              paper_id TEXT, anchor TEXT, vec float[{cc.MODEL_DIM}] distance_metric=cosine);
            """)
            vec_created = True
        else:
            print("note: sqlite-vec not loadable; building without vector tables",
                  file=sys.stderr)

    with con:
        n_sections = 0
        for e in entries:
            con.execute(
                "INSERT INTO papers(id,type,title,year,authors,venue,keywords,"
                "method,dataset,headline_result,subjects,tldr,path) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (e["id"], meta_type(cc.REPO / e["path"]), e["title"], e["year"],
                 "; ".join(e["authors"]), e["venue"],
                 "; ".join(e["keywords"]), e["method"], e["dataset"],
                 e["headline_result"], "; ".join(e["subjects"]), e["tldr"], e["path"]))
            con.executemany("INSERT INTO facets(subject, paper_id) VALUES (?,?)",
                            [(s, e["id"]) for s in e["subjects"]])
            gloss_text = "\n".join(f"{a}: {g}" for a, g in e["glosses"])
            con.execute(
                "INSERT INTO fts_papers(id,title,tldr,glosses,keywords,subjects) "
                "VALUES (?,?,?,?,?,?)",
                (e["id"], e["title"], e["tldr"], gloss_text,
                 "; ".join(e["keywords"]), "; ".join(e["subjects"])))
            full_text = ((cc.REPO / e["path"] / "full.md")
                         .read_text(errors="replace"))
            sec_rows = splitmod.rows(full_text)
            con.executemany("INSERT INTO sections VALUES (?,?,?,?)",
                            [(e["id"], a, ls, le) for a, ls, le in sec_rows])
            n_sections += len(sec_rows)
    con.close()
    print(f"rebuilt {cc.CATALOG.relative_to(cc.REPO)}: {len(entries)} papers, "
          f"{n_sections} section rows, {skipped} skipped, vec tables "
          f"{'created' if vec_created else 'not created'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
