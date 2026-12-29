#!/usr/bin/env python3
"""embed.py — compute doc + section vectors into db/catalog.sqlite.

Usage:
  python3 scripts/embed.py [--force]

For each paper not yet in embed_progress(paper_id, kind, ts):
  - doc vector      = embed(title + "\\n" + tldr)          (NO query prefix)
  - section vectors = one per row of the sections table   (from split.py):
        embed text = gloss text (summary.md) when a gloss exists for the
        anchor, else the section's heading title line
One paper is fully embedded before the next (RAM bound); rows are upserted
into vec_papers / vec_sections. --force re-embeds everything.
"""
import argparse
import re
import sys
import time
from pathlib import Path

import catalog_common as cc


def main(argv):
    ap = argparse.ArgumentParser(description="Embed papers into catalog vec tables.")
    ap.add_argument("--force", action="store_true", help="re-embed all papers")
    args = ap.parse_args(argv)

    con, vec_ok = cc.open_catalog()
    if not vec_ok:
        print("error: sqlite-vec unavailable; cannot store vectors", file=sys.stderr)
        return 1
    have = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name IN ('vec_papers','vec_sections','sections')")}
    missing = {"vec_papers", "vec_sections", "sections"} - have
    if missing:
        print(f"error: catalog lacks {', '.join(sorted(missing))}; "
              "rerun scripts/rebuild.py (without --no-vecs)", file=sys.stderr)
        return 1

    if args.force:
        with con:
            con.execute("DELETE FROM embed_progress")
            con.execute("DELETE FROM vec_papers")
            con.execute("DELETE FROM vec_sections")

    done = {(r[0], r[1]) for r in
            con.execute("SELECT paper_id, kind FROM embed_progress")}
    papers = con.execute(
        "SELECT rowid, id, title, tldr, path FROM papers ORDER BY rowid").fetchall()
    todo = [p for p in papers
            if (p[1], "doc") not in done or (p[1], "sections") not in done]
    if not todo:
        print("nothing to embed (all papers done); use --force to re-embed")
        return 0

    embedder = None
    n_papers = n_sections = 0
    for rowid, pid, title, tldr, rel_path in todo:
        need_doc = (pid, "doc") not in done
        need_sec = (pid, "sections") not in done
        gloss_map, sec_rows, titles = {}, [], {}
        if need_sec:
            _, glosses = cc.parse_summary(
                (Path(cc.REPO) / rel_path / "summary.md").read_text())
            gloss_map = dict(glosses)
            sec_rows = con.execute(
                "SELECT anchor, line_start FROM sections WHERE paper_id=?",
                (pid,)).fetchall()
            sec_rows.sort(key=lambda r: (r[1], 0 if "#" not in r[0] else 1))
            lines = (Path(cc.REPO) / rel_path / "full.md") \
                .read_text(errors="replace").splitlines()
            for anchor, ls in sec_rows:          # heading title per section
                if "#" in anchor or ls - 1 >= len(lines):
                    continue
                raw = lines[ls - 1].strip()
                m = re.match(r"^#{1,6}\s+(.+?)\s*#*$", raw)
                titles[anchor] = m.group(1).strip() if m else anchor
            if not sec_rows:
                print(f"WARN {pid}: no section rows in sections table",
                      file=sys.stderr)
        sec_texts = []                           # gloss preferred, else title
        for anchor, _ls in sec_rows:
            if anchor in gloss_map:
                sec_texts.append((anchor, gloss_map[anchor]))
            else:
                parent = re.sub(r"#c\d+$", "", anchor)
                text = titles.get(anchor) or titles.get(parent) or anchor
                sec_texts.append((anchor, text))
        texts = []
        if need_doc:
            texts.append(f"{title}\n{tldr}")
        texts += [t for _, t in sec_texts]
        if not texts:
            continue
        if embedder is None:
            embedder = cc.Embedder()
        vecs = embedder.embed(texts)
        with con:
            i = 0
            if need_doc:
                con.execute("DELETE FROM vec_papers WHERE rowid=?", (rowid,))
                con.execute("INSERT INTO vec_papers(rowid, vec) VALUES (?,?)",
                            (rowid, cc.vec_blob(vecs[i])))
                con.execute("INSERT OR REPLACE INTO embed_progress VALUES (?,?,?)",
                            (pid, "doc", time.time()))
                i += 1
            if need_sec:
                con.execute("DELETE FROM vec_sections WHERE paper_id=?", (pid,))
                con.executemany(
                    "INSERT INTO vec_sections(paper_id, anchor, vec) VALUES (?,?,?)",
                    [(pid, a, cc.vec_blob(v))
                     for (a, _), v in zip(sec_texts, vecs[i:])])
                con.execute("INSERT OR REPLACE INTO embed_progress VALUES (?,?,?)",
                            (pid, "sections", time.time()))
        n_papers += 1
        n_sections += len(sec_texts)
        part = "doc" if need_doc else ""
        if need_sec:
            part += (" + " if part else "") + f"{len(sec_texts)} sections"
        print(f"embedded {pid} ({part})", file=sys.stderr)
    con.close()
    print(f"embedded {n_papers} papers ({n_sections} section vectors) "
          f"into {cc.CATALOG.relative_to(cc.REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
