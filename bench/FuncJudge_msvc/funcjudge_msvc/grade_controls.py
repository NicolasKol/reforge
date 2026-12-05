"""
grade_controls.py - the pilot's grading command, extended to the recall-control builds and to the
"newer than the cutoff / possibly seen" split.  It runs the pilot's grade_pilot.py unchanged and only adds
truth it does not know about, read from <controls>/grader_registry.json:

  * builds   the recall-control executables (renamed OpenTTD 15.3, its unrenamed rebuild, 18 model-written
             programs): grade_pilot.find_build is extended to their truth folders;
  * pair_keys for a renamed build, the pairing keys at each address are those of its counterpart in the
             unrenamed build (grade_pilot.Side is extended to read them), so function_pair claims between
             an unrenamed 15.3 and a renamed 15.3 are graded by the same grade_pair rule; function_name claims
             on a renamed build are graded against its own (renamed) names;
  * strata   for builds with a strata file (the pilot's 16.0-RC1 P), the graded claims are additionally
             split per model cutoff into NEW (name, resp. body, newer than the cutoff), SEEN and UNKNOWN.

Who calls it: a tool developer, exactly like grade_pilot.py:
    python -X utf8 grade_controls.py grade <claims.jsonl> [--json]
Output: grade_pilot's aggregate summary, plus (strata builds only) "by_stratum".  Nothing else.

Safeguards are grade_pilot's (minimum group size 25 per route/evidence group, aggregates only, every
consultation logged to openttd_analyst\\GRADER_LOG.jsonl and the truth log) plus, for the split:
  * it is computed over exactly the claims grade_pilot graded (same eligibility rule);
  * the naming split is applied to function_name claims, the structural split to function_start,
    function_extent and function_pair claims (pairs: the newer build's address);
  * per kind and task, a cutoff is reported only if its NEW and SEEN groups each hold >= 25 graded claims and
    its UNKNOWN group holds 0 or >= 25; and a further cutoff only if the claims whose class differs from every
    cutoff already reported number >= 25 (otherwise subtracting two cutoffs would expose a small group);
  * the consultation is also logged to controls_analyst\\GRADER_LOG.jsonl.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from funcjudge_msvc import grade_pilot as gp  # noqa: E402  (unchanged; only its build lookup and Side are extended)

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
REGISTRY = json.loads((CONTROLS / "grader_registry.json").read_text(encoding="utf-8"))
CONTROLS_LOG = Path(REGISTRY["_meta"]["grader_log"])
_by_tdir = {os.path.normcase(str(Path(e["truth_dir"]))): e for e in REGISTRY["builds"]}
_strata_by_tdir = {os.path.normcase(str(Path(e["truth_dir"]))): e["file"] for e in REGISTRY.get("strata", [])}

_orig_find_build = gp.find_build


def find_build(sha):
    hit = _orig_find_build(sha)
    if hit:
        return hit
    for e in REGISTRY["builds"]:
        r = Path(e["truth_dir"]) / "build_receipt.json"
        if r.is_file() and json.loads(r.read_text(encoding="utf-8")).get("artifacts", {}).get("exe", {}).get("sha256") == sha:
            return e["release"], e["config"], Path(e["truth_dir"])
    return None


class Side(gp.Side):
    def __init__(self, tdir):
        super().__init__(tdir)
        e = _by_tdir.get(os.path.normcase(str(Path(tdir))))
        if e and e.get("pair_keys"):
            pkf = json.loads(Path(e["pair_keys"]).read_text(encoding="utf-8"))
            pk = pkf["keys_at"]
            self.keys_at = {a: set(pk.get(str(a), [])) or ks for a, ks in self.keys_at.items()}
            self.all_keys = set().union(*self.keys_at.values()) if self.keys_at else set()
            tn = pkf.get("thunk_names_at", {})
            if hasattr(self, "thunk_names") and tn:
                # grade_pilot grades thunk-to-thunk pairs by thunk name; a renamed build's adjustor thunks carry
                # renamed names, so they get their counterparts' names in the unrenamed rebuild
                self.thunk_names = collections.defaultdict(set, {a: set(tn.get(str(a), [])) or ns for a, ns in self.thunk_names.items()})
                self.all_thunk_names = set().union(*self.thunk_names.values()) if self.thunk_names else set()


gp.find_build = find_build
gp.Side = Side

TASK_OF_KIND = {"function_name": "naming", "function_start": "structural", "function_extent": "structural", "function_pair": "structural"}


def strata_split(claims, tdir, min_group):
    """Per kind and task, grade counts per stratum class for every cutoff that passes the rules above."""
    f = _strata_by_tdir.get(os.path.normcase(str(Path(tdir))))
    if not f:
        return None
    st = json.loads(Path(f).read_text(encoding="utf-8"))
    order = st["_meta"]["code_order"]
    names = st["_meta"]["codes"]
    ws = sorted((Path(tdir) / "grading").iterdir())[-1]          # the run grade_pilot just made
    detail = [json.loads(l) for l in open(ws / "detail.jsonl", encoding="utf-8")]
    # the same eligibility rule as grade_pilot (route and, for pairs, evidence groups of >= min_group rows)
    rows = []
    for d in detail:
        c = d["claim"]
        rows.append({"kind": c["kind"], "route": str(c["route"]), "evidence": str(c.get("attrs", {}).get("evidence", "(none)")) if c["kind"] == "function_pair" else None,
                     "grade": d["grade"], "address": c["address"]})
    # virtual-slot name claims are graded by the spike's grader inside grade_pilot; their grades are in
    # the run's claims/grades.json, not in detail.jsonl (extent grades are in neither; not split)
    vg = ws / "claims" / "grades.json"
    if vg.is_file():
        for x in json.loads(vg.read_text(encoding="utf-8"))["claims"]:
            rows.append({"kind": "function_name", "route": str(x["route"]), "evidence": None, "grade": x["grade"], "address": x["address"]})
    eligible = list(rows)
    while True:
        rc = collections.Counter((r["kind"], r["route"]) for r in eligible)
        ec = collections.Counter((r["kind"], r["evidence"]) for r in eligible if r["evidence"] is not None)
        keep = [r for r in eligible if rc[(r["kind"], r["route"])] >= min_group and (r["evidence"] is None or ec[(r["kind"], r["evidence"])] >= min_group)]
        if len(keep) == len(eligible):
            break
        eligible = keep
    out = {"rule": st["_meta"]["rule"], "margin_months": st["_meta"]["margin_months"], "kinds": {}}
    for kind in sorted({r["kind"] for r in eligible}):
        task = TASK_OF_KIND.get(kind)
        if not task:
            continue
        er = [r for r in eligible if r["kind"] == kind]
        codes = st[task]
        cls_of = lambda r, i: names[codes.get(str(r["address"]), "U" * len(order))[i]]
        reported, withheld, shown_sets, shown_sets_named = {}, {}, [], []
        for i, cid in enumerate(order):
            groups = collections.defaultdict(list)
            for r in er:
                groups[cls_of(r, i)].append(r)
            n_new, n_seen, n_unk = len(groups["NEW"]), len(groups["SEEN"]), len(groups["UNKNOWN"])
            if n_new < min_group or n_seen < min_group or 0 < n_unk < min_group:
                withheld[cid] = "a NEW, SEEN or UNKNOWN group under %d claims" % min_group
                continue
            new_set = frozenset(id(r) for r in groups["NEW"])
            same = [c for c, s_ in shown_sets_named if s_ == new_set]
            if same:
                reported[cid] = {"same_classes_as": same[0], "models": st["_meta"]["cutoffs"][cid]["models"]}
                continue
            if any(len(new_set ^ s) < min_group for s in shown_sets):
                withheld[cid] = "differs from an already reported cutoff by fewer than %d claims" % min_group
                continue
            shown_sets.append(new_set)
            shown_sets_named.append((cid, new_set))
            reported[cid] = {"models": st["_meta"]["cutoffs"][cid]["models"], "effective_utc": st["_meta"]["cutoffs"][cid]["effective_utc"],
                             **{g: {"claims": len(v), "grades": dict(collections.Counter(r["grade"] for r in v))} for g, v in sorted(groups.items())}}
        out["kinds"][kind] = {"task": task, "graded": len(er), "by_cutoff": reported, "withheld_cutoffs": withheld}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("grade")
    g.add_argument("claims")
    g.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    claims = [json.loads(x) for x in Path(a.claims).read_text(encoding="utf-8").splitlines() if x.strip()]
    s = gp.grade_file(a.claims)
    hit = find_build(next(iter({c["binary_sha256"] for c in claims})))
    split = strata_split(claims, hit[2], s["minimum_group_size"])
    if split is not None:
        s["by_stratum"] = split
    try:
        with open(CONTROLS_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": os.environ.get("REFORGE_GRADER_WHO", "unspecified"),
                                 "claims_file": str(a.claims), "claims_file_sha256": s["consultation_logged"]["claims_file_sha256"],
                                 "claims": len(claims), "binary": "%s/%s" % (s["release"], s["config"]), "counterpart": s["counterpart"],
                                 "strata_split": split is not None}) + "\n")
    except OSError:
        pass
    if a.json:
        print(json.dumps(s, indent=1))
        return 0
    print("build %s/%s%s, %d claims (minimum group size %d; consultation logged)" % (
        s["release"], s["config"], (", counterpart " + s["counterpart"]) if s["counterpart"] else "", s["claims"], s["minimum_group_size"]))
    for kind, v in s["kinds"].items():
        if "grades" not in v:
            print("%-16s %d claims: %s" % (kind, v["claims"], v["note"]))
            continue
        print("%-16s %d claims, %d graded: %s" % (kind, v["claims"], v["graded"], v["grades"]))
        for route, c in v["by_route"].items():
            print("    route %-30s %s" % (route, c))
        if "denominator" in v:
            d = v["denominator"]
            print("    denominator: %d functions of the newer build have a name that occurs in the older one; %d of them paired right" % (d["functions"], d["of_these_paired_right"]))
    if split:
        for kind, v in split["kinds"].items():
            print("%s split by %s stratum (%d graded):" % (kind, v["task"], v["graded"]))
            for cid, c in v["by_cutoff"].items():
                if "same_classes_as" in c:
                    print("    cutoff %-14s same classes as %s" % (cid, c["same_classes_as"]))
                    continue
                print("    cutoff %-14s %s" % (cid, {k: (x["claims"], x["grades"]) for k, x in c.items() if isinstance(x, dict) and "claims" in x}))
            if v["withheld_cutoffs"]:
                print("    withheld: %s" % ", ".join("%s (%s)" % kv for kv in v["withheld_cutoffs"].items()))
    print("per origin class: rerun with --json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
