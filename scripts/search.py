#!/usr/bin/env python3
"""search.py — the LLM-facing search surface over db/catalog.sqlite.

Usage:
  python3 scripts/search.py -q "<text>" [-k N] [-s <subject prefix>]
                            [--aliases] [--deep] [--list-subjects]

Pipeline: alias expansion (db/aliases.yaml) -> facet prefix filter ->
BM25 (FTS5) + cosine (vec_papers; --deep adds vec_sections with anchors and
line spans joined from the sections table) ->
RRR fusion (1/(60+rank)) -> top-k one-line-per-hit output.
Degrades to BM25-only when vector tables are absent/empty.
"""
import argparse
import re
import sys

import catalog_common as cc

RRF_K = 60


def load_alias_groups():
    try:
        import yaml
        data = yaml.safe_load(cc.ALIASES.read_text()) or {}
        return [g["terms"] for g in data.get("groups", []) if g.get("terms")]
    except FileNotFoundError:
        print(f"note: {cc.ALIASES.relative_to(cc.REPO)} missing; no alias expansion",
              file=sys.stderr)
    except Exception as e:
        print(f"note: aliases unparseable ({e}); no alias expansion", file=sys.stderr)
    return []


def expand_query(query, groups):
    """FTS5 query: tokens ANDed; tokens/phrases matching an alias group are
    replaced by an OR over the whole group. Returns None if no tokens."""
    ql = query.lower().replace("-", " ")
    matched = set()
    # multi-word phrase members match against the raw query text
    for gi, terms in enumerate(groups):
        if any(" " in t and re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", ql)
               for t in terms):
            matched.add(gi)
    for gi in matched:  # strip matched phrases so their tokens are not re-ANDed
        for t in groups[gi]:
            if " " in t:
                ql = re.sub(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", " ", ql)
    parts = []
    for tok in re.findall(r"[a-z0-9]+", ql):
        gi = next((i for i, terms in enumerate(groups) if tok in terms), None)
        if gi is None:
            parts.append(f'"{tok}"')
        elif gi not in matched:
            matched.add(gi)
    for gi in sorted(matched):
        parts.append("(" + " OR ".join(f'"{t}"' for t in groups[gi]) + ")")
    return " AND ".join(parts) if parts else None


def table_names(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def facet_ids(con, prefix):
    p = prefix.strip().strip("/").lower()
    return {r[0] for r in con.execute(
        "SELECT DISTINCT paper_id FROM facets WHERE subject=? OR subject LIKE ?||'/%'",
        (p, p))}


def rrf_add(scores, anchors, items, anchor_of=None):
    """items = [(key, ...)] in best-first rank order; score += 1/(RRF_K+rank)."""
    for rank, item in enumerate(items, 1):
        key = item[0]
        scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
        if anchor_of is not None:
            prev = anchors.get(key)
            if prev is None or item[1] < prev[0]:  # lower rank = better anchor
                anchors[key] = (item[1], anchor_of(key, item))


def main(argv):
    ap = argparse.ArgumentParser(description="Search db/catalog.sqlite.")
    ap.add_argument("-q", "--query", help="free-text query")
    ap.add_argument("-k", type=int, default=10, help="hits to return (default 10)")
    ap.add_argument("-s", "--subject", help="subject path prefix filter")
    ap.add_argument("--aliases", action="store_true",
                    help="expand query terms via db/aliases.yaml groups")
    ap.add_argument("--deep", action="store_true",
                    help="also search section vectors (anchors reported)")
    ap.add_argument("--list-subjects", action="store_true",
                    help="list subjects with paper counts, then exit")
    args = ap.parse_args(argv)
    if args.k < 1:
        ap.error("-k must be >= 1")

    if args.list_subjects:
        con, _ = cc.open_catalog()
        rows = con.execute(
            "SELECT subject, COUNT(DISTINCT paper_id) FROM facets "
            "GROUP BY subject ORDER BY subject").fetchall()
        if not rows:
            print("no subjects in catalog")
            return 0
        for s, n in rows:
            print(f"{s}\t{n}")
        return 0

    if not args.query or not args.query.strip():
        ap.error("-q <text> is required (or use --list-subjects)")

    con, vec_ok = cc.open_catalog()
    tables = table_names(con)
    fts_ok = "fts_papers" in tables
    vec_papers_ok = vec_ok and "vec_papers" in tables
    vec_sections_ok = vec_ok and "vec_sections" in tables

    ids = {}  # papers.rowid -> paper id
    meta = {}  # paper id -> (subjects, title)
    for rowid, pid, subj, title in con.execute(
            "SELECT rowid, id, subjects, title FROM papers"):
        ids[rowid] = pid
        meta[pid] = (subj.replace("; ", ", "), title)

    fset = facet_ids(con, args.subject) if args.subject else None
    if args.subject and not fset:
        print("no hits")
        return 0

    scores, anchors = {}, {}
    n_lists = 0

    # 1) BM25 over FTS5
    if fts_ok:
        fts_query = expand_query(args.query,
                                 load_alias_groups() if args.aliases else [])
        if fts_query:
            sql = ("SELECT id FROM fts_papers WHERE fts_papers MATCH ?")
            params = [fts_query]
            if fset is not None:
                sql += " AND id IN (SELECT paper_id FROM facets WHERE subject=? " \
                       "OR subject LIKE ?||'/%')"
                params += [args.subject.strip().strip("/").lower()] * 2
            sql += " ORDER BY rank"
            rrf_add(scores, anchors, [(r[0],) for r in con.execute(sql, params)])
            n_lists += 1

    # 2) cosine over paper vectors (+ 3) section vectors with --deep)
    if vec_papers_ok or vec_sections_ok:
        from catalog_common import Embedder
        qvec = cc.vec_blob(Embedder().embed([cc.QUERY_PREFIX + args.query])[0])

    if vec_papers_ok:
        n = con.execute("SELECT COUNT(*) FROM vec_papers").fetchone()[0]
        if n:
            if fset is None:
                keep = set(meta)
            else:
                keep = fset
            hits = [(ids[r], d) for r, d in con.execute(
                "SELECT rowid, distance FROM vec_papers WHERE vec MATCH ? AND k=?",
                (qvec, min(n, 5000))) if r in ids and ids[r] in keep]
            hits.sort(key=lambda x: x[1])
            rrf_add(scores, anchors, [(pid,) for pid, _ in hits])
            n_lists += 1
        else:
            print("note: vec_papers empty; BM25 only", file=sys.stderr)
    else:
        print("note: vector index unavailable; BM25 only", file=sys.stderr)

    if args.deep:
        if vec_sections_ok:
            n = con.execute("SELECT COUNT(*) FROM vec_sections").fetchone()[0]
            if n:
                srow = {}  # rowid -> (paper_id, anchor)
                for rowid, pid, anc in con.execute(
                        "SELECT rowid, paper_id, anchor FROM vec_sections"):
                    srow[rowid] = (pid, anc)
                hits = [(srow[r], d) for r, d in con.execute(
                    "SELECT rowid, distance FROM vec_sections WHERE vec MATCH ? AND k=?",
                    (qvec, min(n, 5000))) if r in srow
                    and (fset is None or srow[r][0] in fset)]
                hits.sort(key=lambda x: x[1])
                sec_items = [(pid, rank, anc)
                             for rank, ((pid, anc), _) in enumerate(hits, 1)]
                spans = {}  # (paper_id, anchor) -> (line_start, line_end)
                if "sections" in tables:
                    for p_, a_, ls_, le_ in con.execute(
                            "SELECT paper_id, anchor, line_start, line_end "
                            "FROM sections"):
                        spans[(p_, a_)] = (ls_, le_)

                def sec_anchor(pid_, item):
                    anc = item[2]
                    sp = spans.get((pid_, anc))
                    return f"{anc} L{sp[0]}-L{sp[1]}" if sp else anc

                rrf_add(scores, anchors, sec_items, anchor_of=sec_anchor)
                n_lists += 1
            else:
                print("note: vec_sections empty; no --deep results", file=sys.stderr)
        else:
            print("note: vec_sections unavailable; no --deep results", file=sys.stderr)

    ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:args.k]
    if not ranked:
        print("no hits")
        return 0
    for pid, score in ranked:
        subj, title = meta[pid]
        parts = [pid, f"{score:.4f}", subj]
        if pid in anchors:
            parts.append(f"[{anchors[pid][1]}]")
        parts.append(title)
        print("  ".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
