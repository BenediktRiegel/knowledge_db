#!/usr/bin/env python3
"""split.py — deterministic heading/section engine (brief B400a, D007-P2).

Input: markdown-ish text (as produced by ingest's extract+cleanup).
Output: ordered top-level sections, each {anchor, title, line_start,
line_end, heading_line, chunks} with 1-based line spans over the FULL
text. Leaf spans (chunk spans where present, else the section span) are
non-overlapping and together cover all lines.

Heading candidates (strongest first):
  a) markdown '#..####' lines
  b) numbered:  ^\\s*(\\d+(\\.\\d+)*)\\.?\\s+[A-Z]   (books/surveys)
  c) ALL-CAPS runs: >= 4 letters, >= 60% uppercase, length 4-80, next
     non-empty line is prose; single-word only if it is a keyword
  d) keywords (prefix variants): Abstract, References, Appendices?,
     Appendix [A-Z]?, Conclusion(s)?, Introduction,
     Acknowledg(e)?ments?, Chapter \\d+

Two-column PDF noise guard: a candidate is rejected when its line has
multiple double-space gaps (column gutters), a dot-leader run, a
trailing bare page number (TOC line), or > 30% tiny (1-3 char,
non-stopword) words; numbered/long candidates must additionally look
title-like (>= 50% capitalized words or <= 6 words).

Oversized sections (> 6000 body chars) are split at paragraph
boundaries into ~3000-char leaf chunks with anchors '<slug>#c1',
'<slug>#c2', ...; the original heading stays as parent anchor with a
span covering its chunks (parent/child overlap is intentional; leaves
never overlap). Anchor slugs = slugify(title), uniqueness via numeric
suffix; section anchors carry no year (unlike paper ids).

Self-test: python3 scripts/split.py --selftest
"""
import re
import sys

MAX_SECTION_CHARS = 6000
TARGET_CHUNK_CHARS = 3000
MIN_TAIL_CHUNK = 600

STOPWORDS = {"a", "an", "the", "of", "on", "in", "to", "for", "and", "or",
             "vs", "with", "via", "from", "by", "at", "is", "are", "be",
             "as", "it", "its", "not", "no", "i", "ii", "iii", "iv"}

MD_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
NUMBERED = re.compile(r"^\s*(\d+(\.\d+)*)\.?\s+([A-Z]\S.*)$")
LEAD_NUM = re.compile(r"^\d+(\.\d+)*\.?\s+")
TRAILING_PAGE_NO = re.compile(r"\s\d+$")
DOT_LEADER = re.compile(r"\.\s*\.\s*\.")
GAPS = re.compile(r" {2,}")
WORD = re.compile(r"[A-Za-z0-9.'\u2019-]+")
KW_BODY = (r"abstract|references|appendices|appendix\s+[a-z]|conclusions?|"
           r"introduction|acknowledg(e)?ments?|chapter\s+\d+")
KW_EXACT = re.compile(r"^\s*(?:\d+(\.\d+)*\.?\s+)?(?:%s)\s*[.:]?\s*$" % KW_BODY,
                      re.IGNORECASE)
KW_PREFIX = re.compile(
    r"^\s*(?:\d+(\.\d+)*\.?\s+)?(?P<kw>%s)\b[.:]?\s*(?P<rest>\S.*)$" % KW_BODY,
    re.IGNORECASE)


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _words(s):
    return WORD.findall(s)


def _cap_ratio(s):
    """Fraction of alpha-words that start uppercase (title-look measure)."""
    ws = [w for w in _words(s) if re.search(r"[A-Za-z]", w)]
    if not ws:
        return 1.0
    return sum(1 for w in ws if w[0].isupper()) / len(ws)


def _ratio_ok(title, strip_lead_num=True):
    """Two-column noise guard: reject >30% tiny non-stopword words."""
    t = LEAD_NUM.sub("", title) if strip_lead_num else title
    t = TRAILING_PAGE_NO.sub("", t)
    ws = _words(t)
    if not ws:
        return False
    if len(ws) <= 2:                      # short titles: need one real word
        return any(len(w) >= 4 for w in ws)
    tiny = sum(1 for w in ws if len(w) <= 3 and w.lower() not in STOPWORDS)
    return tiny / len(ws) <= 0.3


def _prose(s):
    return (len(s) >= 25 and len(s.split()) >= 4
            and re.search(r"[a-z]", s) is not None)


def _classify(line, lines, i):
    """Return heading title if line i (0-based) is an accepted heading."""
    s = line.strip()
    if not s:
        return None
    if len(GAPS.findall(line)) >= 2:      # two-column gutter joins
        return None
    if DOT_LEADER.search(s):              # TOC dot leaders
        return None

    # a) markdown '#..####'
    m = MD_HEADING.match(line)
    if m:
        title = m.group(2).strip()
        if TRAILING_PAGE_NO.search(title):
            return None
        if re.search(r"\s(the|a|an|of|to|in|and|or|for|with|on|is|are|be|that|"
                     r"which|but)$", title, re.IGNORECASE):
            return None                   # truncated sentence fragment
        return title if _ratio_ok(title) else None

    # b) numbered  '12.3 Title'
    m = NUMBERED.match(line)
    if m:
        rest = m.group(3).strip()
        ok = not TRAILING_PAGE_NO.search(s)      # TOC line '1 Introduction 2'
        ok = ok and not re.search(r"[.,;:!?.]$", rest)
        ok = ok and rest.count(",") < 2          # author lists -> reference line
        ok = ok and len(re.findall(r"\b[A-Z]\.\s", rest)) < 2  # ref initials
        ws = _words(rest)
        ok = ok and not (len(ws) > 6 and _cap_ratio(rest) < 0.5)
        if ok and re.search(r"[a-z]", rest):
            return s if _ratio_ok(rest, strip_lead_num=False) else None
        # else: fall through (all-caps rest -> rule c; junk -> rejected)

    # c) ALL-CAPS run
    letters = [c for c in s if c.isalpha()]
    if len(letters) >= 4 and 4 <= len(s) <= 80 \
            and sum(1 for c in letters if c.isupper()) / len(letters) >= 0.6:
        ws = _words(s)
        if len(ws) < 2 and not KW_EXACT.match(s):
            return None                   # lone acronym (SARSA), not a heading
        if sum(1 for w in ws if any(c.isdigit() for c in w)) > 1:
            return None                   # journal-footer line (ISSN/ISBN/page)
        if not _prose(next((lines[j].strip() for j in range(i + 1, len(lines))
                            if lines[j].strip()), "")):
            return None
        return s if _ratio_ok(s) else None

    # d) keyword / prefix variant
    km = KW_PREFIX.match(s)
    if km:
        rest = km.group("rest")
        if rest:
            if len(rest) > 60 or re.search(r"[.!?,;:]$", rest) \
                    or re.search(r"\s\d+$", rest) \
                    or re.fullmatch(r"[\d\s.\-\u2013]+", rest):
                return None               # TOC page number / bare number tail
            ws = _words(s)
            if len(ws) > 6 and _cap_ratio(s) < 0.5:
                return None
        return s
    if KW_EXACT.match(s):
        return s
    return None


def _chunk(lines, s1, e1, parent):
    """Split 1-based span [s1..e1] into ~TARGET leaf chunks.

    Chunk #c1 keeps the section's first line (its heading); cuts prefer
    paragraph boundaries (blank lines), falling back to line ends.
    Returns [(anchor, line_start, line_end), ...] or None.
    """
    seg = lines[s1 - 1:e1]
    cuts, cur, last_blank, last_blank_acc, acc = [], 0, 0, 0, 0
    for j, x in enumerate(seg):
        acc += len(x) + 1
        if not x.strip():
            last_blank, last_blank_acc = j + 1, acc   # cut AFTER a blank line
        if acc >= TARGET_CHUNK_CHARS and j + 1 < len(seg):
            cut = last_blank if last_blank > cur \
                and last_blank_acc >= TARGET_CHUNK_CHARS // 2 else j + 1
            cuts.append(cut)
            cur, acc, last_blank, last_blank_acc = cut, 0, cut, 0
    if cuts and sum(len(x) + 1 for x in seg[cuts[-1]:]) < MIN_TAIL_CHUNK:
        cuts.pop()                        # merge tiny tail into previous
    cuts = [c for c in cuts if 0 < c < len(seg)]
    if not cuts:
        return None
    bounds = [0] + cuts + [len(seg)]
    return [(f"{parent}#c{k}", s1 + a, s1 + b - 1)
            for k, (a, b) in enumerate(zip(bounds, bounds[1:]), 1)]


def split(text):
    """markdown-ish text -> list of top-level section dicts (see module doc)."""
    lines = text.splitlines()
    n = len(lines)
    heads = [(i, t) for i, line in enumerate(lines)
             if (t := _classify(line, lines, i)) is not None]
    used = set()

    def fresh_slug(title):
        base = slugify(title) or "section"
        s, k = base, 1
        while s in used:
            k += 1
            s = f"{base}-{k}"
        used.add(s)
        return s

    sections = []
    if heads and any(x.strip() for x in lines[:heads[0][0]]):
        pre = lines[:heads[0][0]]
        title = next((x.strip() for x in pre if x.strip()), "front")
        if len(title) > 120 or title.endswith("."):
            title = "front"
        sections.append({"anchor": fresh_slug(title), "title": title,
                         "line_start": 1, "line_end": heads[0][0],
                         "heading_line": None, "chunks": None})
    for k, (i, title) in enumerate(heads):
        start1 = 1 if (k == 0 and not sections) else i + 1  # absorb blanks
        end1 = heads[k + 1][0] if k + 1 < len(heads) else n  # 0-based == 1-based
        sections.append({"anchor": fresh_slug(title), "title": title,
                         "line_start": start1, "line_end": end1,
                         "heading_line": i + 1, "chunks": None})
    if not heads:
        first = next((x.strip() for x in lines if x.strip()), "")
        title = first if 0 < len(first) <= 120 and not first.endswith(".") \
            else "Full Text"
        sections.append({"anchor": fresh_slug(title), "title": title,
                         "line_start": 1, "line_end": n,
                         "heading_line": None, "chunks": None})
    for sec in sections:                  # chunk oversized bodies
        body1 = sec["heading_line"] + 1 if sec["heading_line"] \
            else sec["line_start"]
        chars = sum(len(x) + 1 for x in lines[body1 - 1:sec["line_end"]])
        if chars > MAX_SECTION_CHARS:
            sec["chunks"] = _chunk(lines, sec["line_start"], sec["line_end"],
                                   sec["anchor"])
    return sections


def rows(text):
    """Flat (anchor, line_start, line_end) rows: parent + its chunks."""
    out = []
    for sec in split(text):
        out.append((sec["anchor"], sec["line_start"], sec["line_end"]))
        out += sec["chunks"] or []
    return out


# ---------------------------------------------------------------- selftest

def _leaf_spans(sections):
    out = []
    for sec in sections:
        out += sec["chunks"] or [(sec["anchor"], sec["line_start"],
                                  sec["line_end"])]
    return sorted(out, key=lambda r: r[1])


def _assert_partition(sections, n_lines):
    leaves = _leaf_spans(sections)
    assert leaves[0][1] == 1 and leaves[-1][2] == n_lines, leaves
    for (_, _, e1), (_, s2, _) in zip(leaves, leaves[1:]):
        assert e1 + 1 == s2, (e1, s2)     # contiguous, non-overlapping
    anchors = [r[0] for sec in sections for r in
               ([(sec["anchor"], 0, 0)] + (sec["chunks"] or []))]
    assert len(anchors) == len(set(anchors)), anchors


def _big_body(paragraphed):
    para = " ".join("Sentence %d discusses quantum reinforcement learning "
                    "methods." % k for k in range(6))
    return "\n".join(para if not paragraphed or p % 2 == 0 else ""
                     for p in range(40)) + "\n"


def selftest():
    # 1) mixed heading rules + guards
    text1 = "\n".join([
        "# Survey Title", "",
        "Front matter prose line one.", "",
        "## Abstract",
        "We survey things. " * 3, "",
        "1 Introduction",
        "We study the problem of learning in quantum environments today.", "",
        "4.1 Quantum Policy and Value Iteration",
        "Detailed discussion of policy iteration with amplitude estimation.", "",
        "3 Methods 47",   # TOC line -> rejected
        "more body text about methods and experiments goes right here.", "",
        "RELATED WORK",
        "Prior studies have examined learning agents in many settings.", "",
        "SARSA",           # lone acronym -> rejected
        "The SARSA update rule is a variant of temporal-difference learning.", "",
        "Appendix A: Error Bounds",
        "Proof details of the error bound lemma follow in this appendix.", "",
    ]) + "\n"
    secs = split(text1)
    anchors = [s["anchor"] for s in secs]
    assert anchors == ["survey-title", "abstract", "1-introduction",
                       "4-1-quantum-policy-and-value-iteration",
                       "related-work", "appendix-a-error-bounds"], anchors
    _assert_partition(secs, len(text1.splitlines()))

    # 2) 20 numbered book chapters
    names = ["Introduction", "Foundations", "Markov Processes",
             "Dynamic Programming", "Tabular Methods", "Monte Carlo",
             "Temporal Differences", "Planning", "Approximation", "Control",
             "Policy Gradients", "Eligibility Traces", "Psychology",
             "Neuroscience", "Applications", "Frontiers", "Connections",
             "Imitation", "Search", "Conclusions"]
    lines2 = ["# Big Book", ""]
    for c, name in enumerate(names, 1):
        lines2 += [f"{c} {name}", "",
                   f"Chapter {c} prose talks about {name.lower()} at length.", ""]
    secs2 = split("\n".join(lines2) + "\n")
    tops = [s for s in secs2 if s["heading_line"]]
    assert len(tops) == 21, len(tops)     # H1 + 20 chapters
    assert [s["anchor"] for s in tops][1:] == \
        [f"{c}-{slugify(n)}" for c, n in enumerate(names, 1)], tops
    _assert_partition(secs2, len(lines2))

    # 3) two-column gutter fragment + TOC line rejected
    text3 = "\n".join([
        "# T", "",
        "INTRO OVERVIEW",
        "This paragraph follows and should count as normal prose content.", "",
        "THE   RESULTS   SHOW",             # gutter gaps -> rejected
        "ordinary sentence continues here with several words of filler text.", "",
        "3 Methods 47",                     # TOC page number -> rejected
        "Another ordinary body line discussing the obtained results here.", "",
    ]) + "\n"
    secs3 = split(text3)
    assert [s["anchor"] for s in secs3] == ["t", "intro-overview"], secs3
    _assert_partition(secs3, len(text3.splitlines()))

    # 4) oversized bodies -> ~3000-char chunks, parent covers them
    for paragraphed in (True, False):
        text4 = "# Big\n\n## Introduction\n\n" + _big_body(paragraphed)
        secs4 = split(text4)
        intro = secs4[-1]
        assert intro["anchor"] == "introduction" and intro["chunks"], intro
        ch = intro["chunks"]
        assert len(ch) >= 2, ch
        assert ch[0][1] == intro["line_start"] and ch[-1][2] == intro["line_end"]
        sizes = [sum(len(x) + 1 for x in text4.splitlines()[a - 1:b])
                 for _, a, b in ch]
        assert all(s <= TARGET_CHUNK_CHARS + 900 for s in sizes), sizes
        assert all(s >= MIN_TAIL_CHUNK for s in sizes), sizes
        for (_, _, e1), (_, s2, _) in zip(ch, ch[1:]):
            assert e1 + 1 == s2, ch
        _assert_partition(secs4, len(text4.splitlines()))

    # 5) junk '##' heading lines rejected (wiedemann-style), CNOT kept
    text5 = "# T\n\n## S A R S\n\nbody line about the algorithm and variants.\n"
    assert [s["anchor"] for s in split(text5)] == ["t"], split(text5)
    text5b = "# T\n\n## 1 2 0 S 0 A 1 S 1 A 12\n\nbody text continues here.\n"
    assert [s["anchor"] for s in split(text5b)] == ["t"], split(text5b)
    text5c = "# T\n\n## CNOT\n\nbody line about the algorithm and variants.\n"
    assert [s["anchor"] for s in split(text5c)] == ["t", "cnot"], split(text5c)

    # 6) heading-less text -> single fallback section, no chunks
    flat = split("Just a paragraph of plain text.\nAnother line.\n")
    assert len(flat) == 1 and not flat[0]["chunks"], flat
    _assert_partition(flat, 2)

    assert rows(text1)[0][0] == "survey-title"
    print("[selftest] split.py: all heading/section/chunk checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(selftest() if "--selftest" in sys.argv[1:] else 0)
