"""
join_tagged.py - stage 3, run version align-msvc-v0.2.0: the D1-D6 join with non-destructive tagging.

    python join_tagged.py --release 15.3 --config P

Nicolas's rule (2026-12-03, PIPELINE_METHODOLOGY section 10 / 14.4): no verdict is overwritten or deleted,
every record keeps every flag, filtering happens only at the evaluation layer.  So, against v0.1.0's final run:
  * verdicts are computed exactly as in v0.1.0's final run (variant D_all_defs_lambdas, D4 + D5 + D6); this is
    checked record by record against that run's alignment_pairs;
  * the FULL candidate list is written (v0.1.0 wrote only the replica representatives after D4); every
    candidate says whether it was in the selection and, if not, which deviation took it out
    (D4_replica / D5_enclosing / D6_parse_error_span), and its replica group;
  * every pair carries its as-written verdict, reasons and best candidate (read from v0.1.0's as-written run)
    and the deviations that changed its verdict (changed_by) or its best candidate (best_changed_by), read
    from v0.1.0's step runs: as_written -D2-> D_names -D1-> D_all_defs -D3-> D_all_defs_lambdas -D4-> +collapse
    -D5-> +nested -D6-> +errspan;
  * P1 folding: reason FOLDED_SHARED_LINE_EVIDENCE (informational, verdict unchanged) + tags fold_group,
    kept_body_source_name (the best TS function: the source the shared line records point to), name_agrees;
    member lists once per group in fold_groups.json;
  * P2 funclets: stay targets; tags is_funclet, funclet_parent, funclet_kind, name_agrees, funclet_parent_name_agrees;
  * P3 replicas: selection unchanged; tags representative_tu, compiland_tu, compiland_tu_in_replica_group,
    representative_is_compiland_tu;
  * P4 TU gate: the code's rule applied; tu_gate.json gives per TU verdict (code rule) and verdict_doc_rule;
  * flags single_candidate (full list) / single_candidate_selection, oracle_verdict, alignment_hc
    (oracle ACCEPT and MATCH and single candidate and overlap_ratio >= 0.95) on the full list and on the selection.
Inputs are v0.1.0's files (read-only, hashes recorded); nothing in v0.1.0 is written.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import sys
import time

from join_pdb_ts.analyze import is_lambda_body, iter_pairs, short_pdb, short_ts
from oracle_ts_cpp.common import LAB, norm_path, out_dir, sha256_file
from join_pdb_ts.join_pdb_ts import iter_ts_functions, load_origin_maps, origin_contains, span_origins
from oracle_ts_cpp.tu_list import load_tus, tu_stem

import join_dwarf_ts  # noqa: E402
from join_dwarf_ts.core.candidate import CandidateResult, detect_header_replication, select_best  # noqa: E402
from join_dwarf_ts.io.schema import AlignmentPair, NonTargetEntry  # noqa: E402
from join_dwarf_ts.policy.profile import JoinProfile  # noqa: E402
from join_dwarf_ts.policy.verdict import AmbiguousReason, JoinVerdict, NoMatchReason  # noqa: E402

RUN_VERSION = "align-msvc-v0.2.0"
VARIANT = "D_all_defs_lambdas"
FINAL_V1 = "D_all_defs_lambdas__line_rows__collapse__nested__errspan"
CHAIN = [("as_written__line_rows", None), ("D_names__line_rows", "D2"), ("D_all_defs__line_rows", "D1"),
         ("D_all_defs_lambdas__line_rows", "D3"), ("D_all_defs_lambdas__line_rows__collapse", "D4"),
         ("D_all_defs_lambdas__line_rows__collapse__nested", "D5"), (FINAL_V1, "D6")]
HC_OVERLAP = 0.95


def names_agree(pdb_name, ts_name):
    a, b = short_pdb(pdb_name), short_ts(ts_name)
    if a is None or b is None:
        return None
    return a == b


def run(release, config):
    t0 = time.time()
    profile = JoinProfile.v0()
    v1 = out_dir(release, config)
    v2 = LAB / "truth" / release / config / RUN_VERSION
    v2.mkdir(parents=True, exist_ok=True)
    ora = v1 / "oracle_pdb_lines"
    pdb_doc = json.loads((ora / "oracle_functions.json").read_text(encoding="utf-8"))
    pdb_report = json.loads((ora / "oracle_report.json").read_text(encoding="utf-8"))
    ts_summary = json.loads((v1 / VARIANT / "oracle_ts" / "oracle_ts_report_summary.json").read_text(encoding="utf-8"))
    prefixes = tuple(pdb_report["excluded_path_prefixes"])

    # ---- P4: TU gate, both rules
    tu_rows = []
    for t in ts_summary["tu_reports_without_error_lists"]:
        tu_rows.append({"tu_path": t["tu_path"], "source": t.get("source"), "n_parse_errors": t["n_parse_errors"],
                        "verdict": t["verdict"], "reasons": t["reasons"],
                        "verdict_doc_rule": t["verdict_if_reject_on_any_error"],
                        "doc_code_disagree": t["verdict"] != t["verdict_if_reject_on_any_error"]})
    tu_verdict = {t["tu_path"]: t for t in tu_rows}
    n_dis = sum(t["doc_code_disagree"] for t in tu_rows)
    log = ["TU gate: code rule (oracle_ts/policy/verdict.py::gate_tu) applied; documented rule (PIPELINE_METHODOLOGY 5.4, "
           "LOCK.md: REJECT on any parse error) disagrees on %d of %d TUs" % (n_dis, len(tu_rows))]
    (v2 / "tu_gate.json").write_text(json.dumps({
        "rule_applied": "code: WARN TU_PARSE_ERROR unless the root has no children (then REJECT); ACCEPT without errors",
        "rule_documented": "REJECT TU_PARSE_ERROR on any parse error",
        "counts_code_rule": dict(collections.Counter(t["verdict"] for t in tu_rows)),
        "counts_doc_rule": dict(collections.Counter(t["verdict_doc_rule"] for t in tu_rows)),
        "tus_where_rules_disagree": n_dis, "tus": tu_rows}, indent=1), encoding="utf-8")

    # ---- step verdicts from v0.1.0 runs (read-only)
    steps = {}
    for run_name, dev in CHAIN:
        steps[run_name] = {p["dwarf_function_id"]: (p["verdict"], p["best_ts_func_id"], p["reasons"])
                           for p in iter_pairs(v1 / "join" / run_name / "alignment_pairs.json.gz")}

    # ---- compiland -> TU
    tus, _ = load_tus(release, config)
    tu_of_obj = {norm_path(t["object"]): tu_stem(t) + ".i" for t in tus}

    # ---- targets
    targets, nontargets = [], []
    for df in pdb_doc["functions"]:
        (targets if df["verdict"] in ("ACCEPT", "WARN") else nontargets).append(df)
    groups_by_rva = collections.defaultdict(list)
    for df in pdb_doc["functions"]:
        if df["pdb"]["folded_group_rva"] is not None:
            groups_by_rva[df["pdb"]["folded_group_rva"]].append(df)
    keyset = set()
    evid = {}
    for df in targets:
        lr = {}
        for row in df["line_rows"]:
            k = (row["file"], row["line"])
            lr[k] = lr.get(k, 0) + row["count"]
        evid[df["function_id"]] = lr
        keyset.update(lr)

    maps = load_origin_maps(v1 / "origin_maps.jsonl.gz", prefixes)
    origin_warnings = [tp for tp, om in maps.items() if not om[2]]
    ts_info, inv = [], collections.defaultdict(list)
    for f in iter_ts_functions(v1 / VARIANT / "oracle_ts" / "oracle_ts_functions.json.gz"):
        tp = f["ts_func_id"].rsplit(":", 3)[0]
        om = maps.get(tp)
        if om is None:
            continue
        seen, first_o, last_o = set(), None, None
        for o in span_origins(om, f["start_line"], f["end_line"]):
            if first_o is None:
                first_o = o
            last_o = o
            if o in keyset:
                seen.add(o)
        if not seen:
            continue
        idx = len(ts_info)
        ts_info.append((f["ts_func_id"], tp, f.get("name"), f.get("context_hash", ""), f["end_byte"] - f["start_byte"],
                        f["start_byte"], first_o, last_o, f["start_line"], f["end_line"], f.get("n_parse_errors_in_span", 0),
                        f.get("kind")))
        for o in seen:
            inv[o].append(idx)
    t_index = time.time() - t0

    sort_key = lambda c: (-c.overlap_ratio, -c.overlap_count, c.span_size, c.tu_path, c.start_byte)
    pairs = []
    check = collections.Counter()
    final_v1 = steps[FINAL_V1]
    for df in targets:
        fid = df["function_id"]
        ev = evid[fid]
        total = sum(ev.values())
        acc = collections.Counter()
        for o, c in ev.items():
            for i in inv.get(o, ()):
                acc[i] += c
        info = {}
        cands = []
        for i, oc in acc.items():
            ti = ts_info[i]
            info[ti[0]] = ti
            cands.append(CandidateResult(ts_func_id=ti[0], tu_path=ti[1], function_name=ti[2], context_hash=ti[3],
                                         overlap_count=oc, total_count=total, overlap_ratio=round(oc / total, 6),
                                         gap_count=total - oc, span_size=ti[4], start_byte=ti[5]))
        cands.sort(key=sort_key)
        # D4: replica groups (representative = best-ranked member)
        group_of, rep_of_group, members = {}, {}, collections.Counter()
        excluded = {}
        reps = []
        for c in cands:
            ti = info[c.ts_func_id]
            key = (c.context_hash, ti[6], ti[7])
            if key not in rep_of_group:
                rep_of_group[key] = c.ts_func_id
                group_of[c.ts_func_id] = len(rep_of_group) - 1
                reps.append(c)
            else:
                group_of[c.ts_func_id] = group_of[rep_of_group[key]]
                excluded[c.ts_func_id] = "D4_replica"
            members[group_of[c.ts_func_id]] += 1
        sel = reps
        # D5
        if len(sel) > 1:
            b = info[sel[0].ts_func_id]
            kept = [sel[0]]
            for c in sel[1:]:
                if origin_contains(info[c.ts_func_id], b):
                    excluded[c.ts_func_id] = "D5_enclosing"
                else:
                    kept.append(c)
            sel = kept
        # D6
        if len(sel) > 1 and info[sel[0].ts_func_id][10] == 0:
            kept = [sel[0]]
            for c in sel[1:]:
                if info[c.ts_func_id][10] > 0:
                    excluded[c.ts_func_id] = "D6_parse_error_span"
                else:
                    kept.append(c)
            sel = kept

        # ---- join.run_join's verdict block, unchanged
        best, near_ties, reasons = select_best(sel, overlap_threshold=profile.overlap_threshold,
                                               epsilon=profile.epsilon, min_overlap_lines=profile.min_overlap_lines)
        if "MULTI_FILE_RANGE" in df["reasons"]:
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

        # consistency with v0.1.0 final run
        v1v = final_v1.get(fid)
        check["verdict equal to v0.1.0 final" if v1v and v1v[0] == jv.value else "verdict DIFFERS from v0.1.0 final"] += 1
        check["best equal to v0.1.0 final" if v1v and v1v[1] == (best.ts_func_id if best else None) else "best DIFFERS from v0.1.0 final"] += 1
        check["reasons equal to v0.1.0 final" if v1v and v1v[2] == uniq else "reasons DIFFER from v0.1.0 final"] += 1

        pdbr = df["pdb"]
        folded = pdbr["folded_group_rva"] is not None
        if folded:
            uniq = uniq + ["FOLDED_SHARED_LINE_EVIDENCE"]
        sel_ids = {c.ts_func_id for c in sel}
        cm = []
        for c in cands:
            ti = info[c.ts_func_id]
            cm.append({"ts_func_id": c.ts_func_id, "tu_path": c.tu_path, "function_name": c.function_name,
                       "context_hash": c.context_hash, "overlap_count": c.overlap_count, "overlap_ratio": c.overlap_ratio,
                       "gap_count": c.gap_count,
                       # additional
                       "kind": ti[11], "replica_group": group_of[c.ts_func_id],
                       "is_replica_representative": excluded.get(c.ts_func_id) != "D4_replica",
                       "in_selection": c.ts_func_id in sel_ids, "excluded_from_selection_by": excluded.get(c.ts_func_id),
                       "n_parse_errors_in_span": ti[10]})
        pair = AlignmentPair(dwarf_function_id=fid, dwarf_function_name=df["name"], dwarf_verdict=df["verdict"],
                             decl_file=df.get("decl_file"), decl_line=df.get("decl_line"), decl_column=df.get("decl_column"),
                             comp_dir=df.get("comp_dir"), best_ts_func_id=best.ts_func_id if best else None,
                             best_tu_path=best.tu_path if best else None, best_ts_function_name=best.function_name if best else None,
                             overlap_count=best.overlap_count if best else 0, total_count=best.total_count if best else total,
                             overlap_ratio=best.overlap_ratio if best else 0.0, gap_count=best.gap_count if best else total,
                             verdict=jv.value, reasons=uniq, candidates=[]).model_dump(mode="json")
        pair["candidates"] = cm
        # as-written view and provenance of change
        aw = steps[CHAIN[0][0]][fid]
        changed_by, best_changed_by = [], []
        prev = aw
        for run_name, dev in CHAIN[1:]:
            cur = steps[run_name][fid]
            if cur[0] != prev[0]:
                changed_by.append(dev)
            if cur[1] != prev[1]:
                best_changed_by.append(dev)
            prev = cur
        # P3
        comp_tu = tu_of_obj.get(norm_path(pdbr.get("compiland")))
        rep_tu = best.tu_path if best else None
        grp = group_of.get(best.ts_func_id) if best else None
        grp_tus = {x["tu_path"] for x in cm if x["replica_group"] == grp} if best else set()
        kept_name = best.function_name if best else None
        btu = tu_verdict.get(best.tu_path) if best else None
        single = len(cands) == 1
        single_sel = len(sel) == 1
        hc_base = df["verdict"] == "ACCEPT" and jv == JoinVerdict.MATCH and best is not None and best.overlap_ratio >= HC_OVERLAP
        pair.update({
            "pdb_origin": df.get("origin"), "pdb_rva": pdbr["rva"], "pdb_folded_group_rva": pdbr["folded_group_rva"],
            "n_candidates": len(cands), "n_candidates_selection": len(sel), "n_near_ties": len(near_ties),
            "n_replicas_of_best": members.get(grp) if best else None,
            "verdict_as_written": aw[0], "reasons_as_written": aw[2], "best_ts_func_id_as_written": aw[1],
            "step_verdicts": {(dev or "as_written"): steps[rn][fid][0] for rn, dev in CHAIN},
            "changed_by": changed_by, "best_changed_by": best_changed_by,
            "tags": {
                "oracle_verdict": df["verdict"], "oracle_reasons": df["reasons"],
                "name_agrees": names_agree(df["name"], kept_name) if best else None,
                "folded_shared_line_evidence": folded,
                "fold_group": hex(pdbr["folded_group_rva"]) if folded else None,
                "n_fold_group_members": pdbr["n_function_records_at_address"] if folded else None,
                "kept_body_source_name": kept_name if folded else None,
                "is_funclet": pdbr["funclet_of"] is not None, "funclet_parent": pdbr["funclet_of"],
                "funclet_kind": pdbr["funclet_kind"],
                "funclet_parent_name_agrees": names_agree(pdbr["funclet_of"], kept_name) if pdbr["funclet_of"] and best else None,
                "is_lambda_body": is_lambda_body(df["name"]),
                "representative_tu": rep_tu, "compiland_tu": comp_tu,
                "compiland_tu_in_replica_group": (comp_tu in grp_tus) if best and comp_tu else None,
                "representative_is_compiland_tu": (comp_tu == rep_tu) if best and comp_tu else None,
                "single_candidate": single, "single_candidate_selection": single_sel,
                "alignment_hc": hc_base and single, "alignment_hc_selection": hc_base and single_sel,
                "best_tu_verdict_code_rule": btu["verdict"] if btu else None,
                "best_tu_verdict_doc_rule": btu["verdict_doc_rule"] if btu else None,
            }})
        pairs.append(pair)

    nts = []
    for df in nontargets:
        pdbr = df["pdb"]
        d = NonTargetEntry(dwarf_function_id=df["function_id"], name=df["name"], dwarf_verdict=df["verdict"],
                           dwarf_reasons=df["reasons"], decl_file=df.get("decl_file"), decl_line=df.get("decl_line"),
                           decl_column=df.get("decl_column"), comp_dir=df.get("comp_dir")).model_dump(mode="json")
        d.update({"pdb_origin": df.get("origin"), "pdb_rva": pdbr["rva"], "pdb_folded_group_rva": pdbr["folded_group_rva"],
                  "tags": {"oracle_verdict": df["verdict"], "oracle_reasons": df["reasons"],
                           "no_line_rows_kind": df.get("no_line_rows_kind"),
                           "folded_shared_line_evidence": pdbr["folded_group_rva"] is not None,
                           "fold_group": hex(pdbr["folded_group_rva"]) if pdbr["folded_group_rva"] is not None else None,
                           "is_funclet": pdbr["funclet_of"] is not None, "funclet_parent": pdbr["funclet_of"],
                           "funclet_kind": pdbr["funclet_kind"], "is_lambda_body": is_lambda_body(df["name"])}})
        nts.append(d)

    # fold groups, once per group
    best_by_id = {p["dwarf_function_id"]: p for p in pairs}
    fgroups = []
    for rva, mem in sorted(groups_by_rva.items()):
        matched = collections.Counter(best_by_id[m["function_id"]]["best_ts_function_name"] for m in mem
                                      if m["function_id"] in best_by_id and best_by_id[m["function_id"]]["verdict"] == "MATCH")
        fgroups.append({"fold_group": hex(rva), "n_members": len(mem),
                        "members": [{"function_id": m["function_id"], "name": m["name"], "oracle_verdict": m["verdict"]} for m in mem],
                        "kept_body_source_names_of_MATCH_members": dict(matched)})
    (v2 / "fold_groups.json").write_text(json.dumps({"fold_groups": fgroups}, separators=(",", ":")), encoding="utf-8")

    head = {"package_name": join_dwarf_ts.PACKAGE_NAME, "joiner_version": join_dwarf_ts.JOINER_VERSION,
            "schema_version": join_dwarf_ts.SCHEMA_VERSION + "+tags.1", "profile_id": "join-pdb-ts-v0-tagged",
            "run_version": RUN_VERSION, "binary_sha256": pdb_report["binary_sha256"], "build_id": pdb_report.get("build_id"),
            "dwarf_profile_id": pdb_report["profile_id"], "ts_profile_id": ts_summary["profile_id"]}
    with gzip.open(v2 / "alignment_pairs.json.gz", "wt", encoding="utf-8", compresslevel=6) as f:
        f.write(json.dumps(head, sort_keys=True)[:-1] + ', "pairs": [\n')
        f.write(",\n".join(json.dumps(p, sort_keys=True, separators=(",", ":")) for p in pairs))
        f.write('\n], "non_targets": [\n')
        f.write(",\n".join(json.dumps(n, sort_keys=True, separators=(",", ":")) for n in nts))
        f.write("\n]}\n")
    census = build_census(pairs, nts)
    rep = {**head, "pair_counts": dict(collections.Counter(p["verdict"].lower() for p in pairs), non_target=len(nts)),
           "consistency_with_v0.1.0_final": dict(check), "log": log,
           "flag_counts": {k: sum(1 for p in pairs if p["tags"][k]) for k in ("alignment_hc", "alignment_hc_selection",
                                                                              "single_candidate", "single_candidate_selection")},
           "thresholds": {"overlap_threshold": profile.overlap_threshold, "epsilon": profile.epsilon,
                          "min_overlap_lines": profile.min_overlap_lines, "alignment_hc_overlap": HC_OVERLAP},
           "excluded_path_prefixes": list(prefixes),
           "seconds": {"index": round(t_index, 1), "total": round(time.time() - t0, 1)},
           "inputs_sha256": {"oracle_pdb_lines/oracle_functions.json": sha256_file(ora / "oracle_functions.json"),
                             VARIANT + "/oracle_ts/oracle_ts_functions.json.gz":
                                 sha256_file(v1 / VARIANT / "oracle_ts" / "oracle_ts_functions.json.gz"),
                             "origin_maps.jsonl.gz": sha256_file(v1 / "origin_maps.jsonl.gz"),
                             **{"join/%s/alignment_pairs.json.gz" % rn: sha256_file(v1 / "join" / rn / "alignment_pairs.json.gz")
                                for rn, _ in CHAIN}}}
    (v2 / "alignment_report.json").write_text(json.dumps(rep, indent=2, sort_keys=True), encoding="utf-8")
    (v2 / "tag_census.json").write_text(json.dumps(census, indent=1, sort_keys=True), encoding="utf-8")
    (v2 / "tag_census.md").write_text(census_md(census), encoding="utf-8")
    return rep


ORIGINS = ["openttd", "vendored_3rdparty", "stdlib", "vcpkg_dependency", "crt_runtime", "compiler_generated"]


def record_tags(p, is_target):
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


def build_census(pairs, nts):
    c = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for p in pairs:
        for tg in record_tags(p, True):
            c[tg][p["verdict"]][p["pdb_origin"]] += 1
    for n in nts:
        for tg in record_tags(n, False):
            c[tg]["NON_TARGET"][n["pdb_origin"]] += 1
    return {tg: {v: dict(o) for v, o in vs.items()} for tg, vs in c.items()}


def census_md(census):
    order = ["MATCH", "AMBIGUOUS", "NO_MATCH", "NON_TARGET"]
    lines = ["| tag / reason | verdict | " + " | ".join(ORIGINS) + " | total |",
             "|---|---|" + "---:|" * (len(ORIGINS) + 1)]
    for tg in sorted(census):
        for v in order:
            o = census[tg].get(v)
            if not o:
                continue
            lines.append("| `%s` | %s | %s | %d |" % (tg, v, " | ".join(str(o.get(x, 0)) if o.get(x) else "·" for x in ORIGINS),
                                                       sum(o.values())))
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    a = ap.parse_args(argv)
    rep = run(a.release, a.config)
    print(json.dumps({k: rep[k] for k in ("pair_counts", "consistency_with_v0.1.0_final", "flag_counts", "log", "seconds")}, indent=1))


if __name__ == "__main__":
    main()
