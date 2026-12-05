"""
join_pdb_ts.py - stage 3 on MSVC/PDB: PDB functions <-> tree-sitter-cpp functions through the #line origin map.

    python join_pdb_ts.py --release 15.3 --config P --variant as_written [--evidence line_rows|line_rows_innermost]
                          [--collapse-replicas] [--tag NAME] [--equivalence-sample N]

Same algorithm as join_dwarf_ts v0 (schema 0.2), with these parts imported unchanged from this repository:
  origin_map.build_origin_map (in preprocess_ts.py), origin_map._is_excluded_path, candidate.CandidateResult,
  candidate.select_best, candidate.detect_header_replication, the verdict enums, JoinProfile thresholds
  (0.7 / 0.02 / 1) and the output schema (AlignmentPair, AlignmentPairsOutput, AlignmentReport, ...).
The verdict block of join.run_join is reproduced line for line (run_join itself cannot be called: it takes
the .i texts in memory, 511 x ~10 MB, and scans every TS function of every TU for every target).

The one implementation change: scoring by an inverted index instead of the forward scan.
  join_dwarf_ts: for each target, for each TS function, for each .i line of its span: origin = forward[line];
                 if origin not yet counted for this TS function: overlap_count += evidence.get(origin, 0)
  here:          for each TS function, the set of distinct non-excluded origins of its span that occur in any
                 target's evidence is computed once; inverted: origin -> TS functions.  For a target,
                 overlap_count(ts) = sum over its evidence origins o with ts in index[o] of evidence[o].
  Both give sum over distinct origins o in span(ts) of evidence[o]; --equivalence-sample N re-scores N targets
  with join_dwarf_ts.core.candidate.score_candidates on rebuilt forward maps and compares every candidate.

Deviation switches (each measured before it is used; ALIGN_MSVC.md deviation list):
  --evidence line_rows_innermost   sensitivity: DWARF-equivalent multiset (inlinee lines at inlined code)
  --nested                         a candidate whose origin span (same file) strictly contains the best
                                   candidate's - the enclosing function of a lambda or local class - is kept
                                   in the candidate list but is not a near-tie (selection runs without it)
  --error-spans                    when the best candidate's span has no parse error, candidates whose span
                                   has one (tree-sitter error recovery: a declaration read as a definition
                                   whose 'body' runs over thousands of following lines) are not near-ties
  --collapse-replicas              candidates with the same (context_hash, first origin, last origin) - one
                                   function replicated by #include into several TUs - are one candidate
                                   (the best-ranked replica stands for the group; n_replicas recorded)
"""
from __future__ import annotations

import argparse
import bisect
import collections
import gzip
import json
import random
import sys
import time
from pathlib import Path

from oracle_ts_cpp.common import norm_path, out_dir, sha256_file

import join_dwarf_ts  # noqa: E402
from join_dwarf_ts.core.candidate import (CandidateResult, TsFunctionInfo, detect_header_replication,  # noqa: E402
                                          score_candidates, select_best)
from join_dwarf_ts.core.origin_map import OriginMap, _is_excluded_path  # noqa: E402
from join_dwarf_ts.io.schema import (AlignmentPair, AlignmentReport, CandidateScoreModel,  # noqa: E402
                                     NonTargetEntry, PairCounts)
from join_dwarf_ts.policy.profile import JoinProfile  # noqa: E402
from join_dwarf_ts.policy.verdict import AmbiguousReason, JoinVerdict, NoMatchReason  # noqa: E402

PROFILE_ID = "join-pdb-ts-v0"


# ---------------------------------------------------------------------------------------- inputs
def load_origin_maps(path: Path, prefixes):
    """tu_path -> (starts, segs, origin_available, n_total_lines); segs: [i0, i1, norm_path|None(excluded), line0]."""
    maps = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            paths = []
            for p in r["paths"]:
                n = norm_path(p)
                paths.append(None if _is_excluded_path(n, prefixes) else n)
            segs = [(a, b, paths[k], ln) for a, b, k, ln in r["segments"]]
            maps[r["tu_path"]] = ([s[0] for s in segs], segs, r["origin_available"], r["n_total_lines"])
    return maps


def span_origins(om, lo, hi):
    """Distinct non-excluded origins (path, line) of .i lines lo..hi inclusive, in .i order, first/last kept."""
    starts, segs = om[0], om[1]
    i = max(bisect.bisect_right(starts, lo) - 1, 0)
    for k in range(i, len(segs)):
        a, b, p, ln = segs[k]
        if a > hi:
            break
        if b < lo or p is None:
            continue
        for x in range(max(a, lo), min(b, hi) + 1):
            yield (p, ln + (x - a))


def forward_map(om, tu_path):
    """Rebuild join_dwarf_ts's OriginMap (forward list) from segments - for the equivalence check only."""
    fwd = [None] * om[3]
    for a, b, p, ln in om[1]:
        if p is None:
            continue
        for x in range(a, b + 1):
            fwd[x] = (p, ln + (x - a))
    return OriginMap(tu_path=tu_path, forward=fwd, origin_available=om[2], n_total_lines=om[3])


def iter_ts_functions(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        head = f.readline()
        for line in f:
            line = line.rstrip("\n").rstrip(",")
            if not line or line.startswith("]"):
                continue
            yield json.loads(line)


# ---------------------------------------------------------------------------------------- join
def origin_contains(outer, inner):
    """outer's origin span (first..last origin, same file) contains inner's, and is not the same span."""
    (of, ol), (inf, inl) = (outer[6], outer[7]), (inner[6], inner[7])
    if None in (of, ol, inf, inl) or not (of[0] == ol[0] == inf[0] == inl[0]):
        return False
    return of[1] <= inf[1] and ol[1] >= inl[1] and (of[1], ol[1]) != (inf[1], inl[1])


def run(release, config, variant, evidence_field="line_rows", collapse=False, tag=None, eq_sample=0, nested=False,
        error_spans=False):
    t_start = time.time()
    profile = JoinProfile.v0()
    base = out_dir(release, config)
    ora_dir = base / "oracle_pdb_lines"
    ts_dir = base / variant / "oracle_ts"
    pdb_doc = json.loads((ora_dir / "oracle_functions.json").read_text(encoding="utf-8"))
    pdb_report = json.loads((ora_dir / "oracle_report.json").read_text(encoding="utf-8"))
    ts_summary = json.loads((ts_dir / "oracle_ts_report_summary.json").read_text(encoding="utf-8"))
    prefixes = tuple(pdb_report["excluded_path_prefixes"])

    # targets / non-targets: join.run_join's partition, unchanged
    targets, non_targets = [], []
    for df in pdb_doc["functions"]:
        v = df.get("verdict", "REJECT")
        if v in ("ACCEPT", "WARN"):
            lr = {}
            for row in df.get(evidence_field, []):
                k = (row["file"], row["line"])
                lr[k] = lr.get(k, 0) + row["count"]
            targets.append({"function_id": df["function_id"], "name": df.get("name"), "verdict": v,
                            "reasons": df.get("reasons", []), "line_rows": lr,
                            "decl_file": df.get("decl_file"), "decl_line": df.get("decl_line"),
                            "decl_column": df.get("decl_column"), "comp_dir": df.get("comp_dir")})
        else:
            non_targets.append(NonTargetEntry(dwarf_function_id=df["function_id"], name=df.get("name"), dwarf_verdict=v,
                                              dwarf_reasons=df.get("reasons", []), decl_file=df.get("decl_file"),
                                              decl_line=df.get("decl_line"), decl_column=df.get("decl_column"),
                                              comp_dir=df.get("comp_dir")))
    pdb_meta = {f["function_id"]: f for f in pdb_doc["functions"]}
    del pdb_doc
    keyset = set()
    for t in targets:
        keyset.update(t["line_rows"])

    maps = load_origin_maps(base / "origin_maps.jsonl.gz", prefixes)
    origin_warnings = [tp for tp, om in maps.items() if not om[2]]

    # TS functions -> inverted index over evidence origins
    ts_info = []                       # (ts_func_id, tu_path, name, context_hash, span_size, start_byte, first_o, last_o, start_line, end_line)
    inv = collections.defaultdict(list)
    n_ts = n_ts_no_map = 0
    all_by_tu = collections.defaultdict(list)
    for f in iter_ts_functions(ts_dir / "oracle_ts_functions.json.gz"):
        n_ts += 1
        tu_path = f["ts_func_id"].rsplit(":", 3)[0]
        om = maps.get(tu_path)
        if om is None:
            n_ts_no_map += 1
            continue
        if eq_sample:
            all_by_tu[tu_path].append(TsFunctionInfo(ts_func_id=f["ts_func_id"], tu_path=tu_path, name=f.get("name"),
                                                     context_hash=f.get("context_hash", ""), start_line=f["start_line"],
                                                     end_line=f["end_line"], start_byte=f["start_byte"], end_byte=f["end_byte"]))
        seen = set()
        first_o = last_o = None
        for o in span_origins(om, f["start_line"], f["end_line"]):
            if first_o is None:
                first_o = o
            last_o = o
            if o in keyset and o not in seen:
                seen.add(o)
        if not seen:
            continue
        idx = len(ts_info)
        ts_info.append((f["ts_func_id"], tu_path, f.get("name"), f.get("context_hash", ""), f["end_byte"] - f["start_byte"],
                        f["start_byte"], first_o, last_o, f["start_line"], f["end_line"], f.get("n_parse_errors_in_span", 0)))
        for o in seen:
            inv[o].append(idx)
    t_index = time.time() - t_start

    pairs, reason_counter, pair_counts = [], collections.Counter(), PairCounts()
    extra = collections.Counter()
    sort_key = lambda c: (-c.overlap_ratio, -c.overlap_count, c.span_size, c.tu_path, c.start_byte)
    eq_ids = set(random.Random(20261203).sample([t["function_id"] for t in targets], min(eq_sample, len(targets)))) if eq_sample else set()
    eq_result = {"sampled": len(eq_ids), "equal": 0, "different": 0, "examples": [],
                 "method": "join_dwarf_ts.core.candidate.score_candidates over ALL TS functions of every TU, on forward "
                           "maps rebuilt from the stored segments; compared: (ts_func_id, overlap_count, overlap_ratio) "
                           "of every candidate, before any collapsing"}
    eq_mine = {}
    for t in targets:
        ev = t["line_rows"]
        total = sum(ev.values())
        acc = collections.Counter()
        if total:
            for o, c in ev.items():
                for idx in inv.get(o, ()):
                    acc[idx] += c
        cands = []
        for idx, oc in acc.items():
            ti = ts_info[idx]
            cands.append(CandidateResult(ts_func_id=ti[0], tu_path=ti[1], function_name=ti[2], context_hash=ti[3],
                                         overlap_count=oc, total_count=total, overlap_ratio=round(oc / total, 6),
                                         gap_count=total - oc, span_size=ti[4], start_byte=ti[5]))
        cands.sort(key=sort_key)
        cands_raw = cands
        n_replicas = {}
        if collapse and cands:
            rep_of = {}
            info_by_id = {ts_info[i][0]: ts_info[i] for i in acc}
            kept = []
            for c in cands:
                ti = info_by_id[c.ts_func_id]
                key = (c.context_hash, ti[6], ti[7])
                if key in rep_of:
                    n_replicas[rep_of[key]] += 1
                    continue
                rep_of[key] = c.ts_func_id
                n_replicas[c.ts_func_id] = 1
                kept.append(c)
            extra["targets whose candidate list shrank by collapsing"] += len(kept) < len(cands)
            extra["candidates removed by collapsing"] += len(cands) - len(kept)
            cands = kept
        if t["function_id"] in eq_ids:
            eq_mine[t["function_id"]] = (ev, [(c.ts_func_id, c.overlap_count, c.overlap_ratio) for c in cands_raw])
        sel = cands
        n_enclosing_dropped = 0
        if nested and len(cands) > 1:
            info_by_id = {ts_info[i][0]: ts_info[i] for i in acc}
            b = info_by_id[cands[0].ts_func_id]
            sel = [cands[0]] + [c for c in cands[1:] if not origin_contains(info_by_id[c.ts_func_id], b)]
            n_enclosing_dropped = len(cands) - len(sel)
            extra["targets with enclosing definitions dropped from selection"] += n_enclosing_dropped > 0
        n_error_dropped = 0
        if error_spans and len(sel) > 1:
            info_by_id = {ts_info[i][0]: ts_info[i] for i in acc}
            if info_by_id[sel[0].ts_func_id][10] == 0:
                kept = [sel[0]] + [c for c in sel[1:] if info_by_id[c.ts_func_id][10] == 0]
                n_error_dropped = len(sel) - len(kept)
                sel = kept
            extra["targets with parse-error candidates dropped from selection"] += n_error_dropped > 0
        # ---- from here: join.run_join's verdict block, unchanged
        best, near_ties, reasons = select_best(sel, overlap_threshold=profile.overlap_threshold,
                                               epsilon=profile.epsilon, min_overlap_lines=profile.min_overlap_lines)
        if "MULTI_FILE_RANGE" in t["reasons"]:
            reasons.append(AmbiguousReason.MULTI_FILE_RANGE_PROPAGATED.value)
        if origin_warnings and best is None:
            reasons.append(NoMatchReason.ORIGIN_MAP_MISSING.value)
        is_replication = False
        if best is not None and near_ties:
            is_replication = detect_header_replication(best, near_ties)
            if is_replication:
                reasons.append(AmbiguousReason.HEADER_REPLICATION_COLLISION.value)
        if best is None or NoMatchReason.NO_CANDIDATES.value in reasons:
            jv = JoinVerdict.NO_MATCH
        elif is_replication or (near_ties and NoMatchReason.LOW_OVERLAP_RATIO.value not in reasons):
            jv = JoinVerdict.AMBIGUOUS
        elif NoMatchReason.LOW_OVERLAP_RATIO.value in reasons:
            jv = JoinVerdict.NO_MATCH
        else:
            jv = JoinVerdict.MATCH
        seen_r, uniq = set(), []
        for r in reasons:
            if r not in seen_r:
                seen_r.add(r)
                uniq.append(r)
        # ---- end of the unchanged block
        cm = [CandidateScoreModel(ts_func_id=c.ts_func_id, tu_path=c.tu_path, function_name=c.function_name,
                                  context_hash=c.context_hash, overlap_count=c.overlap_count,
                                  overlap_ratio=c.overlap_ratio, gap_count=c.gap_count) for c in cands]
        pair = AlignmentPair(dwarf_function_id=t["function_id"], dwarf_function_name=t["name"], dwarf_verdict=t["verdict"],
                             decl_file=t["decl_file"], decl_line=t["decl_line"], decl_column=t["decl_column"], comp_dir=t["comp_dir"],
                             best_ts_func_id=best.ts_func_id if best else None, best_tu_path=best.tu_path if best else None,
                             best_ts_function_name=best.function_name if best else None,
                             overlap_count=best.overlap_count if best else 0,
                             total_count=best.total_count if best else total,
                             overlap_ratio=best.overlap_ratio if best else 0.0,
                             gap_count=best.gap_count if best else total, verdict=jv.value, reasons=uniq, candidates=cm)
        d = pair.model_dump(mode="json")
        # additional fields (never replacing one)
        m = pdb_meta[t["function_id"]]
        d["pdb_origin"] = m.get("origin")
        d["pdb_rva"] = m["pdb"]["rva"]
        d["pdb_folded_group_rva"] = m["pdb"]["folded_group_rva"]
        d["n_candidates"] = len(cands)
        d["n_near_ties"] = len(near_ties)
        if collapse:
            d["n_replicas_of_best"] = n_replicas.get(best.ts_func_id) if best else None
        if nested:
            d["n_enclosing_candidates_not_in_selection"] = n_enclosing_dropped
        if error_spans:
            d["n_parse_error_candidates_not_in_selection"] = n_error_dropped
        if jv == JoinVerdict.AMBIGUOUS:
            info_by_id = {ts_info[i][0]: ts_info[i] for i in acc}
            nt_err = [info_by_id[c.ts_func_id][10] > 0 for c in near_ties]
            best_err = info_by_id[best.ts_func_id][10] > 0
            extra["AMBIGUOUS: best has parse errors in span"] += best_err
            extra["AMBIGUOUS: best clean, every near-tie has parse errors in span"] += (not best_err) and all(nt_err)
            extra["AMBIGUOUS: best clean, some near-tie clean"] += (not best_err) and not all(nt_err)
        pairs.append(d)
        if jv == JoinVerdict.MATCH:
            pair_counts.match += 1
        elif jv == JoinVerdict.AMBIGUOUS:
            pair_counts.ambiguous += 1
        else:
            pair_counts.no_match += 1
        for r in uniq:
            reason_counter[r] += 1
    pair_counts.non_target = len(non_targets)
    if eq_mine:
        ref = collections.defaultdict(list)
        for tp, fl in all_by_tu.items():
            fwd = forward_map(maps[tp], tp)
            for fid, (ev, _) in eq_mine.items():
                ref[fid].extend(score_candidates(ev, fl, fwd))
            del fwd
        for fid, (ev, mine) in eq_mine.items():
            r = sorted(ref[fid], key=sort_key)
            same = [(c.ts_func_id, c.overlap_count, c.overlap_ratio) for c in r] == mine
            eq_result["equal" if same else "different"] += 1
            if not same and len(eq_result["examples"]) < 5:
                eq_result["examples"].append({"function_id": fid, "ref": len(r), "mine": len(mine)})
        del all_by_tu

    name = tag or ("%s__%s%s%s%s" % (variant, evidence_field, "__collapse" if collapse else "", "__nested" if nested else "",
                                     "__errspan" if error_spans else ""))
    jdir = base / "join" / name
    jdir.mkdir(parents=True, exist_ok=True)
    head = {"package_name": join_dwarf_ts.PACKAGE_NAME, "joiner_version": join_dwarf_ts.JOINER_VERSION,
            "schema_version": join_dwarf_ts.SCHEMA_VERSION, "profile_id": PROFILE_ID,
            "binary_sha256": pdb_report["binary_sha256"], "build_id": pdb_report.get("build_id"),
            "dwarf_profile_id": pdb_report["profile_id"], "ts_profile_id": ts_summary["profile_id"]}
    with gzip.open(jdir / "alignment_pairs.json.gz", "wt", encoding="utf-8", compresslevel=6) as f:
        f.write(json.dumps(head, sort_keys=True)[:-1] + ', "pairs": [\n')
        f.write(",\n".join(json.dumps(p, sort_keys=True, separators=(",", ":")) for p in pairs))
        f.write('\n], "non_targets": [\n')
        f.write(",\n".join(json.dumps(n.model_dump(mode="json"), sort_keys=True, separators=(",", ":")) for n in non_targets))
        f.write("\n]}\n")
    tu_hashes = {t["tu_path"]: t["tu_hash"] for t in ts_summary["tu_reports_without_error_lists"]}
    rep = AlignmentReport(binary_sha256=head["binary_sha256"], build_id=head["build_id"], dwarf_profile_id=head["dwarf_profile_id"],
                          ts_profile_id=head["ts_profile_id"], tu_hashes=dict(sorted(tu_hashes.items())), pair_counts=pair_counts,
                          reason_counts=dict(sorted(reason_counter.items())),
                          thresholds={"overlap_threshold": profile.overlap_threshold, "epsilon": profile.epsilon,
                                      "min_overlap_lines": profile.min_overlap_lines},
                          excluded_path_prefixes=list(prefixes)).model_dump(mode="json")
    rep.update(profile_id=PROFILE_ID, variant=variant, evidence_field=evidence_field, collapse_replicas=collapse,
               enclosing_definitions_not_near_ties=nested, parse_error_candidates_not_near_ties=error_spans,
               additional_counts=dict(extra), ts_functions_read=n_ts, ts_functions_without_origin_map=n_ts_no_map,
               ts_functions_indexed=len(ts_info), evidence_origins=len(keyset), index_entries=sum(len(v) for v in inv.values()),
               origin_map_missing_tus=origin_warnings, equivalence_check=eq_result,
               seconds={"index": round(t_index, 1), "total": round(time.time() - t_start, 1)},
               inputs_sha256={"oracle_functions.json": sha256_file(ora_dir / "oracle_functions.json"),
                              "oracle_ts_functions.json.gz": sha256_file(ts_dir / "oracle_ts_functions.json.gz"),
                              "origin_maps.jsonl.gz": sha256_file(base / "origin_maps.jsonl.gz")})
    (jdir / "alignment_report.json").write_text(json.dumps(rep, indent=2, sort_keys=True), encoding="utf-8")
    return rep, pairs, pdb_meta


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--variant", required=True)
    ap.add_argument("--evidence", default="line_rows", choices=("line_rows", "line_rows_innermost"))
    ap.add_argument("--collapse-replicas", action="store_true")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--equivalence-sample", type=int, default=0)
    ap.add_argument("--nested", action="store_true", help="deviation: enclosing definitions are not near-ties")
    ap.add_argument("--error-spans", action="store_true", help="deviation: when the best candidate has no parse error in "
                    "its span, candidates with parse errors in their span are not near-ties")
    a = ap.parse_args(argv)
    rep, _, _ = run(a.release, a.config, a.variant, a.evidence, a.collapse_replicas, a.tag, a.equivalence_sample, a.nested,
                    a.error_spans)
    print(json.dumps({k: rep[k] for k in ("pair_counts", "reason_counts", "additional_counts", "equivalence_check", "seconds",
                                          "ts_functions_indexed", "index_entries")}, indent=1))


if __name__ == "__main__":
    main()
