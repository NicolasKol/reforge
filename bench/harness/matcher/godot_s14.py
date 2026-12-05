"""
godot_s14.py - score the graded Godot v1 run against TOOL_LOOP.md section 14 exactly as written. Reads only the
stored grader outputs (grader_consultations.jsonl); makes no grader call.

    python godot_s14.py > <run dir>/s14_result.md     (also writes <run dir>/s14_result.json)

Section 14.2 rules:
  R = RIGHT_PAIR + RIGHT_PAIR_FOLDED + RIGHT_THUNK_PAIR; W = WRONG_PAIR; NC = NO_COUNTERPART; thunk-only and
  non-start claims in no rate. With a loose block the headline is the loose range
  (W+NC)/(R+W+NC+AMB) .. (W+NC+AMB)/(R+W+NC+AMB), R here also counting RIGHT_PAIR_LOOSE; without it the headline is
  (W+NC)/(R+W+NC) and W/(R+W) is the lower bound. Coverage = paired right / denominator and / all starts.
Section 14.3 verdict (matcher, all steps; high end of the headline rate):
  holds: <= 11.4 % and coverage(den) >= 70 %; partly: <= 15 % and >= 50 % (not holds); fails: otherwise.
Also printed: the same range with RIGHT_THUNK_PAIR left out of the loose view (correction.py's convention, which
produced the OpenTTD comparators), to show whether the verdict depends on it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from targets.lab import lab_root

LOG = lab_root() / "tool_loop" / "grader_consultations.jsonl"
RUN = lab_root() / "tool_loop" / "runs" / "GODOT"
FOLDER = "pair_4.7.1_P_editor__4.7.2_P_editor"
FILES = {"claims_pairs_conf.jsonl": "matcher, all steps", "claims_pairs_noO_step.jsonl": "matcher without order step"}
PRED = {"claims_pairs_conf.jsonl": {"cov_den": 81.5, "cov_all": 68.4, "loose": (9.1, 11.4), "nc": 15.0, "old": 6.6},
        "claims_pairs_noO_step.jsonl": {"cov_den": 67.8, "cov_all": 56.9, "loose": (5.5, 8.0), "nc": None, "old": None}}


def pct(a, b):
    return 100.0 * a / b if b else float("nan")


def counts(g, loose=False, thunk=True):
    g = {k: v for k, v in (g or {}).items() if isinstance(v, int)}
    R = g.get("RIGHT_PAIR", 0) + g.get("RIGHT_PAIR_FOLDED", 0) + (g.get("RIGHT_THUNK_PAIR", 0) if thunk else 0) \
        + (g.get("RIGHT_PAIR_LOOSE", 0) if loose else 0)
    return R, g.get("WRONG_PAIR", 0), g.get("NO_COUNTERPART", 0), g.get("AMBIGUOUS_LOOSE", 0)


def latest():
    out = {}
    for l in LOG.read_text(encoding="utf-8").splitlines():
        r = json.loads(l)
        p = (r.get("experiment") or "").split(":")
        if len(p) == 3 and p[0] == "GODOT" and p[1] == FOLDER and p[2] in FILES:
            out[p[2]] = r
    return out


def verdict(high, cov):
    if high <= 11.4 and cov >= 70:
        return "holds"
    if high <= 15 and cov >= 50:
        return "partly holds"
    return "fails"


def main():
    L = latest()
    res = {}
    for f, label in FILES.items():
        r = L.get(f)
        if not r:
            res[f] = {"missing": True}
            continue
        k = r["raw"]["kinds"]["function_pair"]
        g = k["grades"]
        R, W, NC, _ = counts(g)
        den = k.get("denominator") or {}
        starts = sum((r["raw"].get("oracle_distinct_function_starts_by_origin") or {}).values())
        pr = den.get("of_these_paired_right", 0)
        row = {"consultation": r["n"], "time": r["time"], "label": label, "grades": g,
               "R": R, "W": W, "NC": NC, "nc_rate": pct(W + NC, R + W + NC), "old_rate": pct(W, R + W),
               "cov_den": pct(pr, den.get("functions", 0)), "cov_all": pct(pr, starts),
               "denominator": den.get("functions"), "paired_right": pr, "all_starts": starts,
               "denominator_definition": den.get("definition"),
               "right_unique": g.get("RIGHT_PAIR", 0), "right_folded": g.get("RIGHT_PAIR_FOLDED", 0),
               "right_thunk": g.get("RIGHT_THUNK_PAIR", 0)}
        row["folded_share_of_right"] = pct(row["right_folded"], R)
        if "loose" in k:
            lg = k["loose"]["grades"]
            for name, thunk in (("loose", True), ("loose_no_thunk", False)):
                Rl, Wl, NCl, A = counts(lg, loose=True, thunk=thunk)
                t = Rl + Wl + NCl + A
                row[name] = (pct(Wl + NCl, t), pct(Wl + NCl + A, t), {"R": Rl, "W": Wl, "NC": NCl, "AMB": A})
            row["headline"] = "loose"
            row["high"] = row["loose"][1]
        else:
            row["headline"] = "nc (no loose block)"
            row["high"] = row["nc_rate"]
        row["by_route"] = k.get("by_route")
        row["by_evidence"] = k.get("by_evidence")
        row["loose_by_route"] = (k.get("loose") or {}).get("by_route")
        res[f] = row
    m = res.get("claims_pairs_conf.jsonl", {})
    if "high" in m:
        m["verdict"] = verdict(m["high"], m["cov_den"])
        if "loose_no_thunk" in m:
            m["verdict_no_thunk_convention"] = verdict(m["loose_no_thunk"][1], m["cov_den"])
    (RUN / "s14_result.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    # ---- print
    for f, row in res.items():
        if row.get("missing"):
            print("%s: not graded" % f)
            continue
        print("\n## %s (consultation #%d)" % (row["label"], row["consultation"]))
        print("grades:", json.dumps(row["grades"]))
        print("denominator definition:", row["denominator_definition"])
        print("R %d W %d NC %d | nc %.2f %% | W/(R+W) %.2f %% | coverage den %.1f %% (%d/%s) all %.1f %% (of %d)" % (
            row["R"], row["W"], row["NC"], row["nc_rate"], row["old_rate"], row["cov_den"], row["paired_right"],
            row["denominator"], row["cov_all"], row["all_starts"]))
        if "loose" in row:
            print("loose range %.2f-%.2f %%  %s; without thunk pairs %.2f-%.2f %%" % (
                row["loose"][0], row["loose"][1], row["loose"][2], row["loose_no_thunk"][0], row["loose_no_thunk"][1]))
        print("right unique %d, folded %d (%.1f %% of right), thunk %d" % (row["right_unique"], row["right_folded"],
                                                                         row["folded_share_of_right"], row["right_thunk"]))
        if "verdict" in row:
            print("VERDICT (section 14.3): %s   [high %.2f %%, coverage %.1f %%]" % (row["verdict"], row["high"], row["cov_den"]))
            if "verdict_no_thunk_convention" in row:
                print("verdict under correction.py's loose convention: %s" % row["verdict_no_thunk_convention"])
        for view in ("by_evidence", "by_route", "loose_by_route"):
            for grp, g in sorted((row.get(view) or {}).items()):
                if not isinstance(g, dict) or "note" in g:
                    continue
                if view == "loose_by_route":
                    R_, W_, NC_, A_ = counts(g, loose=True)
                    t = R_ + W_ + NC_ + A_
                    if t >= 25:
                        print("  %-14s %-12s n=%6d  loose %.2f-%.2f %%" % (view, grp, t, pct(W_ + NC_, t), pct(W_ + NC_ + A_, t)))
                else:
                    R_, W_, NC_, _ = counts(g)
                    n = R_ + W_ + NC_
                    if n >= 25:
                        print("  %-14s %-12s n=%6d  nc %.2f %%  W/(R+W) %.2f %%  folded %d" % (
                            view, grp, n, pct(W_ + NC_, n), pct(W_, R_ + W_), g.get("RIGHT_PAIR_FOLDED", 0)))


if __name__ == "__main__":
    main()
