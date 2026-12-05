"""
join_v3.py - stage 3 on MSVC/PDB, run version align-msvc-v0.3.0: every view of the v0.2.0 chain in one pass,
with replicas scored once.

    python -m join_pdb_ts.join_v3 --project godot --release 4.7.2 --config P_editor --inputs <dir> --out <dir>
    python -m join_pdb_ts.join_v3 --project openttd --release 15.3 --config P --inputs <v0.1.0 dir> --out <scratch>
           --compare-v2 <truth>/15.3/P/align-msvc-v0.2.0/alignment_pairs.json.gz       (validation)

Why a new version: v0.2.0 read seven separate join runs (as_written, D_names, D_all_defs, D_all_defs_lambdas,
+D4, +D5, +D6) and wrote every candidate of every target.  On Godot each core-header function is replicated
in about 2,000 TUs: seven runs and full per-pair candidate lists do not fit.  Here:
  * one oracle_ts output (the D_all_defs_lambdas variant) plus the as_written output's ts_func_ids
    (= the root-child function_definitions, oracle_ts's own extraction rule) give every view's candidate set:
      as_written / D2  root-child function_definition         (D2 changes TS names only; the join reads none)
      D1               every function_definition
      D3               + lambda_expression
      D4, D5, D6       D3's candidates with the v0.2.0 selection rules (collapse, enclosing, parse-error spans)
  * TS functions with the same (context_hash, first origin, last origin, set of evidence origins in the span)
    are one replica group.  Their overlap with any target is identical by construction (the score is a sum over
    the span's distinct origins), so a group is scored once.  Within a group members differ only in
    (span_size, tu_path, start_byte), the tie-break keys; every view uses the best-ranked member that view allows.
  * select_best's near-tie rule and detect_header_replication are evaluated on the groups exactly as on the
    expanded member list (near ties = every other member within epsilon; replication = a near tie with the
    best's context_hash in another TU).  The verdict block of join.run_join is unchanged.
  * per pair the candidate list holds one entry per group (the best-ranked member + n_members); the member
    lists are written once, in replica_groups.jsonl.gz.  Nothing is dropped: every member is recoverable.
Validation (ALIGN_MSVC.md section 13): on OpenTTD 15.3 P every view's verdict, best ts_func_id and reasons equal
v0.2.0's step_verdicts / verdict / best / reasons for all 20,118 targets.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import sys
import time
from pathlib import Path

from join_pdb_ts.analyze import is_lambda_body, short_pdb, short_ts
from join_pdb_ts.join_pdb_ts import iter_ts_functions, span_origins
from oracle_ts_cpp.common import norm_path, sha256_file
from oracle_ts_cpp.project import get as get_project
from oracle_ts_cpp.tu_list import tu_stem

import join_dwarf_ts  # noqa: E402
from join_dwarf_ts.core.origin_map import _is_excluded_path  # noqa: E402
from join_dwarf_ts.policy.profile import JoinProfile  # noqa: E402
from join_dwarf_ts.policy.verdict import (AmbiguousReason, InformationalReason, JoinVerdict,  # noqa: E402
                                          MatchReason, NoMatchReason)

RUN_VERSION = "align-msvc-v0.3.0"
VIEWS = ["as_written", "D2", "D1", "D3", "D4", "D5", "D6"]
HC_OVERLAP = 0.95


# ------------------------------------------------------------------------------------ streaming inputs
def iter_json_array(path: Path, key: str, chunk=1 << 22):
    """Elements of the top-level array `key` of a big one-line JSON document, one at a time."""
    dec = json.JSONDecoder()
    marker = json.dumps(key) + ":["
    with open(path, encoding="utf-8") as f:
        buf = ""
        while marker not in buf:
            more = f.read(chunk)
            if not more:
                raise ValueError("%s: no array %s" % (path, key))
            buf = buf[-len(marker):] + more
        pos = buf.index(marker) + len(marker)
        while True:
            while True:
                while pos < len(buf) and buf[pos] in " ,\n\r\t":
                    pos += 1
                if pos < len(buf) and buf[pos] == "]":
                    return
                try:
                    obj, end = dec.raw_decode(buf, pos)
                    break
                except json.JSONDecodeError:
                    more = f.read(chunk)
                    if not more:
                        raise
                    buf = buf[pos:] + more
                    pos = 0
            yield obj
            pos = end
            if pos > chunk:
                buf = buf[pos:]
                pos = 0


def load_origin_maps(path, prefixes, P):
    maps = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            cwd = r.get("cwd")
            paths = []
            for p in r["paths"]:
                n = P.path_norm(p, cwd)
                paths.append(None if _is_excluded_path(n, prefixes) else n)
            segs = [(a, b, paths[k], ln) for a, b, k, ln in r["segments"]]
            maps[r["tu_path"]] = ([s[0] for s in segs], segs, r["origin_available"], r["n_total_lines"])
    return maps


def origin_contains(o, i):
    """join_pdb_ts.origin_contains on (first_o, last_o) pairs."""
    (of, ol), (inf, inl) = o, i
    if None in (of, ol, inf, inl) or not (of[0] == ol[0] == inf[0] == inl[0]):
        return False
    return of[1] <= inf[1] and ol[1] >= inl[1] and (of[1], ol[1]) != (inf[1], inl[1])


def names_agree(pdb_name, ts_name):
    a, b = short_pdb(pdb_name), short_ts(ts_name)
    if a is None or b is None:
        return None
    return a == b


# ------------------------------------------------------------------------------------ selection
class Cand:
    """One replica group as a candidate in one view: its best-ranked allowed member stands for it."""
    __slots__ = ("g", "count", "ratio", "gap", "rep", "n", "tus", "hash")

    def __init__(self, g, count, total, rep, n, tus, h):
        self.g, self.count, self.ratio, self.gap = g, count, round(count / total, 6), total - count
        self.rep, self.n, self.tus, self.hash = rep, n, tus, h

    def key(self):
        # join_dwarf_ts sort key on the representative: (-ratio, -count, span_size, tu_path, start_byte)
        return (-self.ratio, -self.count, self.rep[1], self.rep[2], self.rep[3])


def select(cands, profile, expanded):
    """join_dwarf_ts.core.candidate.select_best + detect_header_replication on groups.
    expanded=True: views without D4 (every member of a group is a candidate of its own);
    expanded=False: D4 and later (one candidate per collapse group).  Returns (best, n_near_ties, reasons, replication)."""
    reasons = []
    if not cands:
        return None, 0, [NoMatchReason.NO_CANDIDATES.value], False
    best = cands[0]
    if best.count < profile.min_overlap_lines:
        return None, 0, [NoMatchReason.NO_CANDIDATES.value], False
    if best.ratio < profile.overlap_threshold:
        reasons.append(NoMatchReason.LOW_OVERLAP_RATIO.value)
    near = 0
    repl = False
    best_tu = best.rep[2]
    for c in cands:
        if abs(c.ratio - best.ratio) > profile.epsilon:
            continue
        m = c.n if expanded else 1
        if c is best:
            m -= 1
            if expanded and c.n > 1 and any(tu != best_tu for tu in c.tus):
                repl = True
        elif c.hash == best.hash and (any(tu != best_tu for tu in c.tus) if expanded else c.rep[2] != best_tu):
            repl = True
        near += m
    if near:
        reasons.append("NEAR_TIE")
    elif NoMatchReason.LOW_OVERLAP_RATIO.value not in reasons:
        reasons.append(MatchReason.UNIQUE_BEST.value)
    if best.gap > 0:
        reasons.append(InformationalReason.PC_LINE_GAP.value)
    return best, near, reasons, repl and near > 0


def verdict_block(best, near, reasons, repl, multi_file, origin_warnings):
    """join.run_join's verdict block, unchanged in substance."""
    if multi_file:
        reasons.append(AmbiguousReason.MULTI_FILE_RANGE_PROPAGATED.value)
    if origin_warnings and best is None:
        reasons.append(NoMatchReason.ORIGIN_MAP_MISSING.value)
    if best is not None and near and repl:
        reasons.append(AmbiguousReason.HEADER_REPLICATION_COLLISION.value)
    if best is None or NoMatchReason.NO_CANDIDATES.value in reasons:
        jv = JoinVerdict.NO_MATCH
    elif (best is not None and near and repl) or (near and NoMatchReason.LOW_OVERLAP_RATIO.value not in reasons):
        jv = JoinVerdict.AMBIGUOUS
    elif NoMatchReason.LOW_OVERLAP_RATIO.value in reasons:
        jv = JoinVerdict.NO_MATCH
    else:
        jv = JoinVerdict.MATCH
    seen, uniq = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return jv.value, uniq


# ------------------------------------------------------------------------------------ run
def run(project, release, config, inputs: Path, out: Path, compare_v2=None):
    t0 = time.time()
    P = get_project(project)
    profile = JoinProfile.v0()
    out.mkdir(parents=True, exist_ok=True)
    ora = inputs / "oracle_pdb_lines"
    pdb_report = json.loads((ora / "oracle_report.json").read_text(encoding="utf-8"))
    prefixes = tuple(pdb_report["excluded_path_prefixes"])
    aw_summary = json.loads((inputs / "as_written" / "oracle_ts" / "oracle_ts_report_summary.json").read_text(encoding="utf-8"))
    fin_summary = json.loads((inputs / "D_all_defs_lambdas" / "oracle_ts" / "oracle_ts_report_summary.json").read_text(encoding="utf-8"))

    # ---- PDB records (streamed); targets keep their evidence
    recs, evid, keyset = [], {}, set()
    for df in iter_json_array(ora / "oracle_functions.json", "functions"):
        p = df["pdb"]
        r = {"function_id": df["function_id"], "name": df["name"], "verdict": df["verdict"], "reasons": df["reasons"],
             "origin": df.get("origin"), "no_line_rows_kind": df.get("no_line_rows_kind"),
             "decl_file": df.get("decl_file"), "decl_line": df.get("decl_line"), "decl_column": df.get("decl_column"),
             "comp_dir": df.get("comp_dir"), "rva": p["rva"], "folded_group_rva": p["folded_group_rva"],
             "n_at_address": p["n_function_records_at_address"], "funclet_of": p["funclet_of"],
             "funclet_kind": p["funclet_kind"], "compiland": p.get("compiland")}
        if df["verdict"] in ("ACCEPT", "WARN"):
            lr = {}
            for row in df["line_rows"]:
                k = (row["file"], row["line"])
                lr[k] = lr.get(k, 0) + row["count"]
            evid[df["function_id"]] = lr
            keyset.update(lr)
        recs.append(r)
    t_pdb = time.time() - t0

    # ---- TS functions -> replica groups
    maps = load_origin_maps(inputs / "origin_maps.jsonl.gz", prefixes, P)
    origin_warnings = [tp for tp, om in maps.items() if not om[2]]
    root_ids = set(f["ts_func_id"] for f in iter_ts_functions(inputs / "as_written" / "oracle_ts" / "oracle_ts_functions.json.gz"))
    tu_ix, tu_names = {}, []
    gid_of = {}                 # group key -> group id
    g_hash, g_fo, g_lo, g_members = [], [], [], []
    inv = collections.defaultdict(list)
    n_ts = n_ts_indexed = 0
    for f in iter_ts_functions(inputs / "D_all_defs_lambdas" / "oracle_ts" / "oracle_ts_functions.json.gz"):
        n_ts += 1
        tp = f["ts_func_id"].rsplit(":", 3)[0]
        om = maps.get(tp)
        if om is None:
            continue
        seen, fo, lo = set(), None, None
        for o in span_origins(om, f["start_line"], f["end_line"]):
            if fo is None:
                fo = o
            lo = o
            if o in keyset:
                seen.add(o)
        if not seen:
            continue
        n_ts_indexed += 1
        kind = f.get("kind", "function_definition")
        flags = (1 if f["ts_func_id"] in root_ids else 0) | (2 if kind == "lambda_expression" else 0)
        key = (f.get("context_hash", ""), fo, lo, frozenset(seen))
        g = gid_of.get(key)
        if g is None:
            g = gid_of[key] = len(g_hash)
            g_hash.append(key[0])
            g_fo.append(fo)
            g_lo.append(lo)
            g_members.append([])
            for o in seen:
                inv[o].append(g)
        ti = tu_ix.get(tp)
        if ti is None:
            ti = tu_ix[tp] = len(tu_names)
            tu_names.append(tp)
        # member: (ts_func_id, span_size, tu_path, start_byte, flags, n_parse_errors, name, kind)
        g_members[g].append((f["ts_func_id"], f["end_byte"] - f["start_byte"], tp, f["start_byte"], flags,
                             f.get("n_parse_errors_in_span", 0), f.get("name"), kind))
    del gid_of, root_ids
    for m in g_members:
        m.sort(key=lambda x: (x[1], x[2], x[3]))
    t_index = time.time() - t0

    allow = {"as_written": lambda fl: fl & 1 and not fl & 2, "D2": lambda fl: fl & 1 and not fl & 2,
             "D1": lambda fl: not fl & 2, "D3": lambda fl: True}
    tu_gate = {t["tu_path"]: t for t in aw_summary["tu_reports_without_error_lists"]}
    tus, _ = P.load_tus(release, config)
    tu_of_obj = {norm_path(t["object"]): tu_stem(t) + ".i" for t in tus}

    v2 = None
    if compare_v2:
        v2 = {}
        with gzip.open(compare_v2, "rt", encoding="utf-8") as f:
            f.readline()
            for line in f:
                s = line.rstrip("\n").rstrip(",")
                if s.startswith("], \"non_targets\""):
                    break
                if s.startswith("{"):
                    d = json.loads(s)
                    v2[d["dwarf_function_id"]] = (d["step_verdicts"], d["verdict"], d["best_ts_func_id"],
                                                 [r for r in d["reasons"] if r != "FOLDED_SHARED_LINE_EVIDENCE"],
                                                 d["verdict_as_written"], d["best_ts_func_id_as_written"], d["reasons_as_written"])
    check = collections.Counter()
    census = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    counts = collections.Counter()
    pf = gzip.open(out / "alignment_pairs.json.gz", "wt", encoding="utf-8", compresslevel=6)
    head = {"package_name": join_dwarf_ts.PACKAGE_NAME, "joiner_version": join_dwarf_ts.JOINER_VERSION,
            "schema_version": join_dwarf_ts.SCHEMA_VERSION + "+tags.1+groups.1", "profile_id": "join-pdb-ts-v0-tagged",
            "run_version": RUN_VERSION, "project": project, "binary_sha256": pdb_report["binary_sha256"],
            "build_id": pdb_report.get("build_id"), "dwarf_profile_id": pdb_report["profile_id"],
            "ts_profile_id": fin_summary["profile_id"]}
    pf.write(json.dumps(head, sort_keys=True)[:-1] + ', "pairs": [\n')
    first = True
    used_groups = set()
    for r in recs:
        fid = r["function_id"]
        if fid not in evid:
            continue
        ev = evid[fid]
        total = sum(ev.values())
        acc = collections.Counter()
        for o, c in ev.items():
            for g in inv.get(o, ()):
                acc[g] += c
        views = {}
        cands_by_view = {}
        for v in ("as_written", "D1", "D3"):
            cl = []
            for g, cnt in acc.items():
                mem = [m for m in g_members[g] if allow[v](m[4])]
                if mem:
                    cl.append(Cand(g, cnt, total, mem[0], len(mem), [m[2] for m in mem], g_hash[g]))
            cl.sort(key=Cand.key)
            cands_by_view[v] = cl
            views[v] = select(cl, profile, expanded=True)
        views["D2"] = views["as_written"]
        # D4: collapse on (context_hash, first origin, last origin), best-ranked replica stands for the group
        seen_k, d4 = set(), []
        for c in cands_by_view["D3"]:
            k = (c.hash, g_fo[c.g], g_lo[c.g])
            if k in seen_k:
                continue
            seen_k.add(k)
            d4.append(c)
        views["D4"] = select(d4, profile, expanded=False)
        d5 = d4
        if len(d4) > 1:
            b = (g_fo[d4[0].g], g_lo[d4[0].g])
            d5 = [d4[0]] + [c for c in d4[1:] if not origin_contains((g_fo[c.g], g_lo[c.g]), b)]
        views["D5"] = select(d5, profile, expanded=False)
        d6 = d5
        if len(d5) > 1 and d5[0].rep[5] == 0:
            d6 = [d5[0]] + [c for c in d5[1:] if c.rep[5] == 0]
        views["D6"] = select(d6, profile, expanded=False)

        mf = "MULTI_FILE_RANGE" in r["reasons"]
        res = {}
        for v in VIEWS:
            best, near, reasons, repl = views[v]
            jv, uniq = verdict_block(best, near, list(reasons), repl, mf, origin_warnings)
            res[v] = (jv, uniq, best)
        fv, freasons, fbest = res["D6"]
        changed_by = [VIEWS[i] for i in range(1, len(VIEWS)) if res[VIEWS[i]][0] != res[VIEWS[i - 1]][0]]
        best_changed_by = [VIEWS[i] for i in range(1, len(VIEWS))
                           if (res[VIEWS[i]][2].rep[0] if res[VIEWS[i]][2] else None) != (res[VIEWS[i - 1]][2].rep[0] if res[VIEWS[i - 1]][2] else None)]
        if v2 is not None:
            o = v2.get(fid)
            mine = {v: res[v][0] for v in VIEWS}
            theirs = {("as_written" if k == "as_written" else k): val for k, val in o[0].items()} if o else None
            check["step verdicts equal v0.2.0" if o and theirs == mine else "step verdicts DIFFER"] += 1
            check["final verdict equal" if o and o[1] == fv else "final verdict DIFFERS"] += 1
            check["final best equal" if o and o[2] == (fbest.rep[0] if fbest else None) else "final best DIFFERS"] += 1
            check["final reasons equal" if o and o[3] == freasons else "final reasons DIFFER"] += 1
            awb = res["as_written"][2]
            check["as-written best equal" if o and o[5] == (awb.rep[0] if awb else None) else "as-written best DIFFERS"] += 1
            check["as-written reasons equal" if o and o[6] == res["as_written"][1] else "as-written reasons DIFFER"] += 1
            if o and theirs != mine and check["examples"] < 5:
                check["examples"] += 1
                print("DIFF", fid, mine, theirs, file=sys.stderr)
        folded = r["folded_group_rva"] is not None
        reasons_out = freasons + (["FOLDED_SHARED_LINE_EVIDENCE"] if folded else [])
        d3 = cands_by_view["D3"]
        sel6 = {c.g for c in d6}
        sel4 = {c.g for c in d4}
        sel5 = {c.g for c in d5}
        cand_out = []
        for c in d3:
            used_groups.add(c.g)
            ex = None if c.g in sel6 else ("D4_replica" if c.g not in sel4 else "D5_enclosing" if c.g not in sel5 else "D6_parse_error_span")
            cand_out.append({"ts_func_id": c.rep[0], "tu_path": c.rep[2], "function_name": c.rep[6], "context_hash": c.hash,
                             "overlap_count": c.count, "overlap_ratio": c.ratio, "gap_count": c.gap, "kind": c.rep[7],
                             "replica_group": c.g, "n_members": c.n, "in_selection": c.g in sel6,
                             "excluded_from_selection_by": ex, "n_parse_errors_in_span": c.rep[5]})
        best = fbest
        comp_tu = tu_of_obj.get(norm_path(r["compiland"]))
        grp_tus = set(m[2] for m in g_members[best.g]) if best else set()
        btu = tu_gate.get(best.rep[2]) if best else None
        single = len(d3) == 1 and d3[0].n == 1
        single_sel = len(d6) == 1
        hc_base = r["verdict"] == "ACCEPT" and fv == "MATCH" and best is not None and best.ratio >= HC_OVERLAP
        aw = res["as_written"]
        pair = {"dwarf_function_id": fid, "dwarf_function_name": r["name"], "dwarf_verdict": r["verdict"],
                "decl_file": r["decl_file"], "decl_line": r["decl_line"], "decl_column": r["decl_column"], "comp_dir": r["comp_dir"],
                "best_ts_func_id": best.rep[0] if best else None, "best_tu_path": best.rep[2] if best else None,
                "best_ts_function_name": best.rep[6] if best else None,
                "overlap_count": best.count if best else 0, "total_count": total,
                "overlap_ratio": best.ratio if best else 0.0, "gap_count": best.gap if best else total,
                "verdict": fv, "reasons": reasons_out, "candidates": cand_out,
                "pdb_origin": r["origin"], "pdb_rva": r["rva"], "pdb_folded_group_rva": r["folded_group_rva"],
                "n_candidates": sum(c.n for c in d3), "n_candidate_groups": len(d3), "n_candidates_selection": len(d6),
                "n_near_ties": views["D6"][1], "n_replicas_of_best": best.n if best else None,
                "verdict_as_written": aw[0], "reasons_as_written": aw[1], "best_ts_func_id_as_written": aw[2].rep[0] if aw[2] else None,
                "step_verdicts": {v: res[v][0] for v in VIEWS}, "changed_by": changed_by, "best_changed_by": best_changed_by,
                "tags": {
                    "oracle_verdict": r["verdict"], "oracle_reasons": r["reasons"],
                    "name_agrees": names_agree(r["name"], best.rep[6]) if best else None,
                    "folded_shared_line_evidence": folded, "fold_group": hex(r["folded_group_rva"]) if folded else None,
                    "n_fold_group_members": r["n_at_address"] if folded else None,
                    "kept_body_source_name": best.rep[6] if folded and best else None,
                    "is_funclet": r["funclet_of"] is not None, "funclet_parent": r["funclet_of"], "funclet_kind": r["funclet_kind"],
                    "funclet_parent_name_agrees": names_agree(r["funclet_of"], best.rep[6]) if r["funclet_of"] and best else None,
                    "is_lambda_body": is_lambda_body(r["name"]),
                    "representative_tu": best.rep[2] if best else None, "compiland_tu": comp_tu,
                    "compiland_tu_in_replica_group": (comp_tu in grp_tus) if best and comp_tu else None,
                    "representative_is_compiland_tu": (comp_tu == best.rep[2]) if best and comp_tu else None,
                    "single_candidate": single, "single_candidate_selection": single_sel,
                    "alignment_hc": hc_base and single, "alignment_hc_selection": hc_base and single_sel,
                    "best_tu_verdict_code_rule": btu["verdict"] if btu else None,
                    "best_tu_verdict_doc_rule": btu["verdict_if_reject_on_any_error"] if btu else None}}
        pf.write(("" if first else ",\n") + json.dumps(pair, sort_keys=True, separators=(",", ":")))
        first = False
        counts[fv] += 1
        for tg in tags_of(pair, True):
            census[tg][fv][r["origin"]] += 1
    pf.write('\n], "non_targets": [\n')
    first = True
    for r in recs:
        if r["function_id"] in evid:
            continue
        nt = {"dwarf_function_id": r["function_id"], "name": r["name"], "dwarf_verdict": r["verdict"], "dwarf_reasons": r["reasons"],
              "decl_file": r["decl_file"], "decl_line": r["decl_line"], "decl_column": r["decl_column"], "comp_dir": r["comp_dir"],
              "pdb_origin": r["origin"], "pdb_rva": r["rva"], "pdb_folded_group_rva": r["folded_group_rva"],
              "tags": {"oracle_verdict": r["verdict"], "oracle_reasons": r["reasons"], "no_line_rows_kind": r["no_line_rows_kind"],
                       "folded_shared_line_evidence": r["folded_group_rva"] is not None,
                       "fold_group": hex(r["folded_group_rva"]) if r["folded_group_rva"] is not None else None,
                       "is_funclet": r["funclet_of"] is not None, "funclet_parent": r["funclet_of"],
                       "funclet_kind": r["funclet_kind"], "is_lambda_body": is_lambda_body(r["name"])}}
        pf.write(("" if first else ",\n") + json.dumps(nt, sort_keys=True, separators=(",", ":")))
        first = False
        counts["NON_TARGET"] += 1
        for tg in tags_of(nt, False):
            census[tg]["NON_TARGET"][r["origin"]] += 1
    pf.write("\n]}\n")
    pf.close()
    with gzip.open(out / "replica_groups.jsonl.gz", "wt", encoding="utf-8", compresslevel=6) as f:
        for g in sorted(used_groups):
            f.write(json.dumps({"replica_group": g, "context_hash": g_hash[g], "first_origin": g_fo[g], "last_origin": g_lo[g],
                                "members": [{"ts_func_id": m[0], "tu_path": m[2], "root_child": bool(m[4] & 1),
                                             "lambda": bool(m[4] & 2), "n_parse_errors_in_span": m[5]} for m in g_members[g]]},
                               separators=(",", ":")) + "\n")
    tu_rows = [{"tu_path": t["tu_path"], "source": t.get("source"), "n_parse_errors": t["n_parse_errors"], "verdict": t["verdict"],
                "verdict_doc_rule": t["verdict_if_reject_on_any_error"],
                "doc_code_disagree": t["verdict"] != t["verdict_if_reject_on_any_error"]} for t in tu_gate.values()]
    (out / "tu_gate.json").write_text(json.dumps({
        "rule_applied": "code: WARN TU_PARSE_ERROR unless the root has no children (then REJECT); ACCEPT without errors",
        "rule_documented": "REJECT TU_PARSE_ERROR on any parse error",
        "counts_code_rule": dict(collections.Counter(t["verdict"] for t in tu_rows)),
        "counts_doc_rule": dict(collections.Counter(t["verdict_doc_rule"] for t in tu_rows)),
        "tus_where_rules_disagree": sum(t["doc_code_disagree"] for t in tu_rows), "tus": tu_rows}, indent=1), encoding="utf-8")
    cen = {tg: {v: dict(o) for v, o in vs.items()} for tg, vs in census.items()}
    (out / "tag_census.json").write_text(json.dumps(cen, indent=1, sort_keys=True), encoding="utf-8")
    (out / "tag_census.md").write_text(census_md(cen, origins_of(cen)), encoding="utf-8")
    from oracle_ts_cpp.preprocess_ts import peak_ws_mb
    rep = {**head, "pair_counts": {k.lower(): v for k, v in counts.items()},
           "validation_against_v0.2.0": dict(check) if v2 is not None else None,
           "flag_counts": {k: sum(1 for _ in ()) for k in ()},
           "ts_functions_read": n_ts, "ts_functions_indexed": n_ts_indexed, "replica_groups": len(g_hash),
           "replica_groups_used": len(used_groups), "evidence_origins": len(keyset),
           "thresholds": {"overlap_threshold": profile.overlap_threshold, "epsilon": profile.epsilon,
                          "min_overlap_lines": profile.min_overlap_lines, "alignment_hc_overlap": HC_OVERLAP},
           "excluded_path_prefixes": list(prefixes), "origin_map_missing_tus": origin_warnings,
           "seconds": {"pdb": round(t_pdb, 1), "index": round(t_index, 1), "total": round(time.time() - t0, 1)},
           "peak_ws_mb": peak_ws_mb(),
           "inputs_sha256": {"oracle_pdb_lines/oracle_functions.json": sha256_file(ora / "oracle_functions.json"),
                             "origin_maps.jsonl.gz": sha256_file(inputs / "origin_maps.jsonl.gz"),
                             "as_written/oracle_ts/oracle_ts_functions.json.gz":
                                 sha256_file(inputs / "as_written" / "oracle_ts" / "oracle_ts_functions.json.gz"),
                             "D_all_defs_lambdas/oracle_ts/oracle_ts_functions.json.gz":
                                 sha256_file(inputs / "D_all_defs_lambdas" / "oracle_ts" / "oracle_ts_functions.json.gz")}}
    fc = collections.Counter()
    for tg, vs in cen.items():
        if tg in ("alignment_hc=True", "alignment_hc_selection=True", "single_candidate=True", "single_candidate_selection=True"):
            fc[tg] = sum(sum(o.values()) for o in vs.values())
    rep["flag_counts"] = dict(fc)
    (out / "alignment_report.json").write_text(json.dumps(rep, indent=2, sort_keys=True), encoding="utf-8")
    return rep


def tags_of(p, is_target):
    t = p["tags"]
    out = ["oracle_verdict=" + t["oracle_verdict"]] + ["oracle_reason:" + r for r in t["oracle_reasons"]]
    out += ["folded_shared_line_evidence=%s" % t["folded_shared_line_evidence"], "is_funclet=%s" % t["is_funclet"],
            "is_lambda_body=%s" % t["is_lambda_body"]]
    if t["is_funclet"]:
        out.append("funclet_kind=%s" % t["funclet_kind"])
    if not is_target:
        out.append("no_line_rows_kind=%s" % t["no_line_rows_kind"])
        return out
    out += ["join_reason:" + r for r in p["reasons"]]
    out += ["verdict_as_written=" + p["verdict_as_written"]]
    out += ["changed_by:" + d for d in p["changed_by"]] or ["changed_by=none"]
    out += ["best_changed_by:" + d for d in p["best_changed_by"]] or ["best_changed_by=none"]
    for k in ("name_agrees", "representative_is_compiland_tu", "compiland_tu_in_replica_group", "single_candidate",
              "single_candidate_selection", "alignment_hc", "alignment_hc_selection", "best_tu_verdict_doc_rule"):
        out.append("%s=%s" % (k, t[k]))
    if t["folded_shared_line_evidence"]:
        out.append("folded & name_agrees=%s" % t["name_agrees"])
    if t["is_funclet"]:
        out.append("funclet & parent_name_agrees=%s" % t["funclet_parent_name_agrees"])
    if p["n_replicas_of_best"] and p["n_replicas_of_best"] > 1:
        out.append("best has replicas (>1 TU)")
    return out


def origins_of(cen):
    pref = ["openttd", "godot", "vendored_3rdparty", "stdlib", "vcpkg_dependency", "crt_runtime", "compiler_generated"]
    seen = {o for vs in cen.values() for os_ in vs.values() for o in os_}
    return [o for o in pref if o in seen] + sorted(o for o in seen if o not in pref and o is not None)


def census_md(census, origins):
    order = ["MATCH", "AMBIGUOUS", "NO_MATCH", "NON_TARGET"]
    lines = ["| tag / reason | verdict | " + " | ".join(origins) + " | total |", "|---|---|" + "---:|" * (len(origins) + 1)]
    for tg in sorted(census):
        for v in order:
            o = census[tg].get(v)
            if not o:
                continue
            lines.append("| `%s` | %s | %s | %d |" % (tg, v, " | ".join(str(o.get(x)) if o.get(x) else "·" for x in origins),
                                                       sum(o.values())))
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="openttd")
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--compare-v2", default=None)
    a = ap.parse_args(argv)
    rep = run(a.project, a.release, a.config, Path(a.inputs), Path(a.out), a.compare_v2)
    print(json.dumps({k: rep[k] for k in ("pair_counts", "validation_against_v0.2.0", "flag_counts", "seconds", "peak_ws_mb",
                                          "replica_groups", "ts_functions_indexed")}, indent=1))


if __name__ == "__main__":
    main()
