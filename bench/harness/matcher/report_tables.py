"""
report_tables.py - markdown tables from the grades.json files that grade_run.py wrote (no grader call).

    python report_tables.py <runs dir> > tables.md

Definitions used in every table:
  right    = RIGHT_* grades (RIGHT_PAIR, RIGHT_PAIR_FOLDED; RIGHT_UNIQUE/FOLDED/LOOSE for names)
  wrong    = WRONG_* grades
  other    = every other grade (THUNK_NEW/OLD, NOT_A_FUNCTION_START_NEW, NO_COUNTERPART): the claim is
             not a pair of two function records, it is neither counted right nor wrong
  err %    = wrong / (right + wrong)
  coverage = the grader's "of_these_paired_right" / "functions" (newer build's functions whose name
             also occurs in the older build); only claims in groups of >= 25 claims are graded
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def rw(g):
    g = g or {}
    r = sum(v for k, v in g.items() if k.startswith("RIGHT") and isinstance(v, int))
    w = sum(v for k, v in g.items() if k.startswith("WRONG") and isinstance(v, int))
    o = sum(v for k, v in g.items() if not k.startswith(("RIGHT", "WRONG")) and isinstance(v, int))
    return r, w, o


def err(r, w):
    return "%.2f" % (100 * w / (r + w)) if r + w else "-"


def cov(d):
    if not d or not d.get("functions"):
        return "-", None
    return "%.1f %%" % (100 * d["of_these_paired_right"] / d["functions"]), d["functions"]


def summary_rows(G, label):
    out = []
    names = {"claims_pairs_conf.jsonl": "matcher (all steps)", "claims_pairs_noO_step.jsonl": "matcher without order step",
             "claims_fuzzy_alone.jsonl": "fuzzy alone after vslot anchors (t=0)", "claims_keys.jsonl": "keys, structural",
             "claims_keys_hash.jsonl": "keys + code hash"}
    for f, nm in names.items():
        v = G.get(f)
        if not v:
            continue
        r, w, o = rw(v["grades"])
        c, den = cov(v["denominator"])
        out.append("| %s | %s | %s | %d | %d | %d | %s | %s | %s | #%d |" % (
            label, nm, v["claims"], r, w, o, err(r, w), c, den, v["consultation"]))
    for f, v in sorted(G.items()):
        if f.startswith("claims_names_"):
            r, w, o = rw(v["grades"])
            out.append("| %s | ctor/dtor names on %s | %s | %d | %d | %d | %s | - | - | #%d |" % (
                label, f[len("claims_names_"):-6], v["claims"], r, w, o, err(r, w), v["consultation"]))
    return out


def route_table(v, title, key="by_route"):
    lines = ["", "**%s**" % title, "", "| group | claims graded | right | wrong | other | err % |", "|---|---:|---:|---:|---:|---:|"]
    items = []
    for k, g in (v.get(key) or {}).items():
        if not isinstance(g, dict) or "claims" in g and "note" in g:
            continue
        r, w, o = rw(g)
        items.append((-(r + w + o), k, r, w, o))
    for _, k, r, w, o in sorted(items):
        lines.append("| `%s` | %d | %d | %d | %d | %s |" % (k, r + w + o, r, w, o, err(r, w)))
    small = [g for g in (v.get(key) or {}).values() if isinstance(g, dict) and "note" in g]
    if small:
        lines.append("| groups under 25 claims (not graded) | %s | | | | |" % sum(g.get("claims", 0) for g in small))
    return lines


def main(argv):
    runs = Path(argv[0])
    out = ["| pair | tool | claims | right | wrong | other | err % | coverage | denominator | consultation |",
           "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    details = []
    for side in sys.argv[2].split(",") if len(sys.argv) > 2 else ("FINAL_dev", "FINAL_heldback"):
        for d in sorted((runs / side).glob("*")):
            gp = d / "grades.json"
            if not gp.exists():
                continue
            G = json.loads(gp.read_text(encoding="utf-8"))
            label = {"FINAL_dev": "dev ", "FINAL_heldback": "held-back "}.get(side, side.lower() + " ") + d.name
            out += summary_rows(G, label)
            details.append("\n### %s\n" % label)
            if "claims_pairs_conf.jsonl" in G:
                details += route_table(G["claims_pairs_conf.jsonl"], "matcher by confidence class (rule in match.conf_rule)")
                details += route_table(G["claims_pairs_conf.jsonl"], "matcher by producing step", "by_evidence")
            if "claims_pairs_step.jsonl" in G:
                details += route_table(G["claims_pairs_step.jsonl"], "matcher by evidence pattern", "by_evidence")
            if "claims_fuzzy_alone.jsonl" in G:
                details += route_table(G["claims_fuzzy_alone.jsonl"], "fuzzy alone: mutual-best candidates by score bin (threshold curve)")
            if "claims_fuzzy_curve.jsonl" in G:
                details += route_table(G["claims_fuzzy_curve.jsonl"], "fuzzy step inside the pipeline: candidates by score bin")
            if "claims_keys.jsonl" in G:
                details += route_table(G["claims_keys.jsonl"], "structural keys by route and depth (depth curve)")
                details += route_table(G["claims_keys.jsonl"], "structural keys by confidence class (rule in run_loop.key_conf)", "by_evidence")
            if "claims_keys_hash.jsonl" in G:
                details += route_table(G["claims_keys_hash.jsonl"], "keys + code hash by route and depth")
            for f in sorted(G):
                if f.startswith("claims_names_"):
                    details += route_table(G[f], "names on %s" % f[13:-6])
    print("\n".join(out))
    print("\n".join(details))


if __name__ == "__main__":
    main(sys.argv[1:])
