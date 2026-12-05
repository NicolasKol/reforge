"""
identity_pilot.py - truth side: which functions of an older build are the counterpart of a function of a newer
build of a *different* release, under three identities.  Used by grade_pilot.py (function_pair, loose block)
and by pairs_pilot.py.

    python identity_pilot.py --old 15.3 --new 16.0-RC1 --old-config P [--new-config P]
Writes <lab>/truth/pairs/identity_<old>_<oldcfg>__<new>_<newcfg>.json  (truth side; never in the analyst tree)

Identities, for each distinct function start b of the newer build:
  strict     a PDB name (decorated, else qualified) at b also names a start in the older build.  This is what
             function_pair grades since 2026-11-29.
  qualified  the qualified name without parameters (`Class::Method`, class keywords normalised) at b names a
             start in the older build.  Survives a changed signature, `const`, calling convention.
             Overloads share a qualified name: unique only if the name is at exactly one start in each build.
  source     the source function containing b's line records (recall-controls' function table, innermost
             extent, as their oracle join does) is mapped to the older release through a line diff of the
             two source trees (`git diff --no-index -U0`): the new function's unchanged lines are carried to
             their old line numbers, and the old source function holding most of them is its counterpart.
             Survives renames.  Independent of names.  Unique only if it leads to exactly one older start.
Cross-check (written into the file): where the strict identity is unique on both sides, how often the
source identity is unique and agrees.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
from funcjudge_msvc.grade_pilot import LAB, norm_class  # noqa: E402

STRATA_ROOT = LAB.parent / "controls" / "strata"
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SEP = chr(92)


def out_path(old, ocfg, new, ncfg):
    return LAB / "truth" / "pairs" / ("identity_%s_%s__%s_%s.json" % (old, ocfg, new, ncfg))


# ----------------------------------------------------------------------------- source side
def source_functions(release):
    """{file (repo-relative, lower, '/'): [(start, end, qual)]} from recall-controls' function table."""
    p = STRATA_ROOT / release / "function_table.jsonl"
    idx = collections.defaultdict(list)
    for line in p.read_text(encoding="utf-8").splitlines():
        k = json.loads(line)["key"]
        idx[k["file"].lower()].append((k["start"], k["end"], k.get("qual")))
    return idx


def line_maps(old, new):
    """{new file: (old file, segments)}; segments = [(new_from, new_to, old_from)] for unchanged runs.
    Files absent from the diff are identical (identity map); added files have no map."""
    src = LAB / "src"
    a, b = "openttd-%s/src" % old, "openttd-%s/src" % new
    r = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--no-index", "-M", "-U0", "--no-color", a, b],
                       cwd=str(src), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode not in (0, 1):
        raise SystemExit("git diff failed: " + r.stderr[:500])
    hunks = collections.defaultdict(list)
    renames, added, cur_old, cur_new = {}, set(), None, None
    for ln in r.stdout.splitlines():
        if ln.startswith("--- "):
            cur_old = None if ln[4:] == "/dev/null" else ln[4:].split(a + "/", 1)[-1].lower()
        elif ln.startswith("+++ "):
            cur_new = None if ln[4:] == "/dev/null" else ln[4:].split(b + "/", 1)[-1].lower()
            if cur_new and cur_old is None:
                added.add(cur_new)
            elif cur_new and cur_old != cur_new:
                renames[cur_new] = cur_old
            hunks[cur_new]  # touch: the file is in the diff
        elif ln.startswith("@@") and cur_new:
            m = HUNK.match(ln)
            os_, ol, ns, nl = int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1)
            hunks[cur_new].append((os_, ol, ns, nl))
    maps = {}
    for f, hs in hunks.items():
        if f is None or f in added:
            continue
        segs, inplace, op, np_ = [], [], 1, 1
        for os_, ol, ns, nl in hs:
            n0 = ns if nl else ns + 1
            o0 = os_ if ol else os_ + 1
            if n0 > np_:
                segs.append((np_, n0 - 1, op))
            if ol == nl and nl > 0:
                inplace.append((n0, n0 + nl - 1, o0))      # k lines replaced by k lines: line i for line i
            np_, op = n0 + nl, o0 + ol
        segs.append((np_, 10 ** 9, op))
        maps["src/" + f] = ("src/" + renames.get(f, f), segs, inplace)
    return maps, {"src/" + f for f in added}


def map_line(segs, n):
    for nf, nt, of in segs:
        if nf <= n <= nt:
            return of + (n - nf)
    return None


def source_counterparts(old, new):
    """{(file, start, end) of a new source function: ((file, start, end) of the old one, carried, ratio)}"""
    so, sn = source_functions(old), source_functions(new)
    maps, added = line_maps(old, new)
    out, stats = {}, collections.Counter()
    for f, fns in sn.items():
        if f in added:
            stats["new file"] += len(fns)
            continue
        of, segs, inplace = maps.get(f, (f, None, []))
        olds = so.get(of, [])
        for s, e, _q in fns:
            carried = [n if segs is None else map_line(segs, n) for n in range(s, e + 1)]
            carried = [c for c in carried if c is not None]
            how = "unchanged lines"
            if not carried and inplace:
                # fallback: every line of the function was edited; carry it by position through hunks that
                # replace k lines with k lines (a renamed one-line function, for example)
                carried = [c for c in (map_line(inplace, n) for n in range(s, e + 1)) if c is not None]
                how = "lines edited in place"
            if not carried:
                stats["no unchanged line"] += 1
                continue
            votes = collections.Counter()
            for c in carried:
                inner = [(oe - os_, os_, oe) for os_, oe, _ in olds if os_ <= c <= oe]
                if inner:
                    _, os_, oe = min(inner)
                    votes[(of, os_, oe)] += 1
            if not votes:
                stats["unchanged lines outside any old function"] += 1
                continue
            best, n = votes.most_common(1)[0]
            if n * 2 <= len(carried):
                stats["no old function holds most unchanged lines"] += 1
                continue
            out[(f, s, e)] = (best, n, round(n / len(carried), 3), how)
            stats["mapped by " + how] += 1
    return out, dict(stats)


# ----------------------------------------------------------------------------- binary side
def load_build(rel, cfg):
    o = json.loads((LAB / "truth" / rel / cfg / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    by_rva = collections.defaultdict(list)
    for f in o["functions"]:
        if f["ranges"]:
            by_rva[f["pdb"]["rva"]].append(f)
    return by_rva


def src_keys(recs, idx, release):
    """Source functions (file, start, end) holding the records' line spans, innermost first; join as in
    pairs_pilot.stratum_of (dominant file, line_min..line_max inside the extent)."""
    marker = (SEP + "src" + SEP + "openttd-" + release + SEP).lower()
    keys = set()
    for r in recs:
        f = (r.get("dominant_file") or "").lower()
        if marker not in f or r.get("line_min") is None:
            continue
        rel = f.split(marker, 1)[1].replace(SEP, "/")
        cands = [(e - s, s, e) for s, e, _ in idx.get(rel, []) if s <= r["line_min"] and r["line_max"] <= e]
        if cands:
            _, s, e = min(cands)
            keys.add((rel, s, e))
    return keys


def build(old, ocfg, new, ncfg):
    t0 = time.time()
    A, B = load_build(old, ocfg), load_build(new, ncfg)
    strict = lambda recs: {r["linkage_name"] or r["name"] for r in recs}  # noqa: E731
    qual = lambda recs: {norm_class(r["name"]) for r in recs if r.get("name")}  # noqa: E731
    a_strict, a_qual, b_qual = collections.defaultdict(set), collections.defaultdict(set), collections.defaultdict(set)
    for a, recs in A.items():
        for k in strict(recs):
            a_strict[k].add(a)
        for k in qual(recs):
            a_qual[k].add(a)
    for b, recs in B.items():
        for k in qual(recs):
            b_qual[k].add(b)
    so, sn = source_functions(old), source_functions(new)
    smap, sstats = source_counterparts(old, new)
    a_src = collections.defaultdict(set)
    for a, recs in A.items():
        for k in src_keys(recs, so, old):
            a_src[k].add(a)
    ident, cc = {}, collections.Counter()
    for b, recs in B.items():
        st = sorted(set().union(*[a_strict.get(k, set()) for k in strict(recs)]))
        qn = qual(recs)
        qa = sorted(set().union(*[a_qual.get(k, set()) for k in qn])) if qn else []
        q_unique = len(qa) == 1 and all(len(b_qual[k]) == 1 for k in qn if k in a_qual)
        sk = src_keys(recs, sn, new)
        olds = {smap[k][0] for k in sk if k in smap}
        hows = sorted({smap[k][3] for k in sk if k in smap})
        sa = sorted(set().union(*[a_src.get(k, set()) for k in olds])) if olds else []
        ident[b] = {"strict": st, "qualified": qa, "qualified_unique": q_unique, "source": sa,
                    "source_unique": len(sa) == 1, "source_how": hows, "source_status": "mapped" if sa else ("no source function" if not sk else
                                                                                       "not carried to the old release" if not olds else
                                                                                       "old source function has no start")}
        # cross-check: strict unique on both sides -> does source agree?
        if len(st) == 1 and len(strict(A[st[0]]) & strict(recs)) and len(recs) == 1 and len(A[st[0]]) == 1:
            if not sa:
                cc["strict unique, source: " + ident[b]["source_status"]] += 1
            elif len(sa) > 1:
                cc["strict unique, source ambiguous" + (" (contains it)" if st[0] in sa else " (does not contain it)")] += 1
            else:
                cc["strict unique, source unique (%s) and %s" % ("/".join(hows), "agrees" if sa == st else "DISAGREES")] += 1
    res = {"old": old, "old_config": ocfg, "new": new, "new_config": ncfg, "seconds": round(time.time() - t0, 1),
           "source_map_stats": sstats, "crosscheck_source_vs_strict": dict(cc),
           "coverage": {"new starts": len(ident),
                        "strict counterpart": sum(1 for v in ident.values() if v["strict"]),
                        "qualified counterpart": sum(1 for v in ident.values() if v["qualified"]),
                        "qualified unique": sum(1 for v in ident.values() if v["qualified_unique"]),
                        "source counterpart": sum(1 for v in ident.values() if v["source"]),
                        "source unique": sum(1 for v in ident.values() if v["source_unique"]),
                        "loose only (no strict, qualified or source unique)": sum(1 for v in ident.values() if not v["strict"] and (v["qualified_unique"] or v["source_unique"]))},
           "by_new_rva": {str(b): v for b, v in ident.items()}}
    p = out_path(old, ocfg, new, ncfg)
    p.parent.mkdir(exist_ok=True)
    tmp = p.with_suffix(".tmp%d" % os.getpid())        # two graders may build the same table at once
    tmp.write_text(json.dumps(res), encoding="utf-8")
    os.replace(tmp, p)
    return res


def load(old, ocfg, new, ncfg, create=True):
    """The identity table for a pair of builds of different releases ({int new rva: entry}), built on first use."""
    p = out_path(old, ocfg, new, ncfg)
    if not p.is_file():
        if not create:
            return None
        build(old, ocfg, new, ncfg)
    d = json.loads(p.read_text(encoding="utf-8"))
    return {int(k): v for k, v in d["by_new_rva"].items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--old-config", required=True)
    ap.add_argument("--new-config")
    a = ap.parse_args(argv)
    r = build(a.old, a.old_config, a.new, a.new_config or a.old_config)
    print(json.dumps({k: r[k] for k in ("seconds", "source_map_stats", "crosscheck_source_vs_strict", "coverage")}, indent=1))


if __name__ == "__main__":
    sys.exit(main())
