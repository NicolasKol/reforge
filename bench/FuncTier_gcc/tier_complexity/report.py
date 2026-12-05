"""RESULT.md from the per-program JSON files of one output folder."""
from __future__ import annotations

from .summary import METRICS, TIERS

# Quoted for the comparison line only, never recomputed here: the corrected re-run of the C lab
# (15 programs, GCC, O0-O3), 2026-11-27, the numbers behind the redrawn Figure 4.
LAB_REFERENCE = {
    "source": "C lab, corrected re-run of 2026-11-27 (Figure 4); quoted, not recomputed",
    "GOLD": {"n": 560, "cyclomatic_median": 2, "bb_count_median": 5},
    "SILVER": {"n": 127, "cyclomatic_median": 5, "bb_count_median": 9},
    "BRONZE": {"n": 15, "cyclomatic_median": 2, "bb_count_median": 5},
}

SHORT = {"cyclomatic": "cyclomatic", "bb_count": "basic blocks", "loc_decompiled": "decompiled lines"}


def _f(v):
    if v is None:
        return "–"
    if isinstance(v, float):
        return "%.2f" % v if abs(v) < 100 else "%.1f" % v
    if isinstance(v, int):
        return "{:,}".format(v)
    return str(v)


def _pct(v):
    return "–" if v is None else "%.1f%%" % (100 * v)


def _label(doc):
    return "%s %s %s (%s, %s)" % (doc["target"], doc["version"], doc["build"], doc["run"], doc["stage5"])


def _table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return out


def render(docs: list[dict]) -> str:
    L = ["# Structural complexity per confidence tier", "",
         "Written by `python -m bench.FuncTier_gcc.tier_complexity`; one JSON per program in this folder.",
         "Aggregates only. Rows without a Ghidra function (`bb_count` null, `cyclomatic` a placeholder 0) are "
         "counted as dropped and never enter a distribution. Quantiles interpolate linearly (pandas default). "
         "`none` = rows without a tier, shown for reference.", ""]
    for d in docs:
        L.append("- %s" % _label(d))
    L += ["", "## Medians per tier (n / median cyclomatic / median basic blocks)", ""]
    rows = []
    for d in docs:
        for view, v in d["views"].items():
            if v.get("missing"):
                continue
            cells = [d["target"], view]
            for t in TIERS:
                a = v["groups"][t]["all"]
                cells.append("%s / %s / %s" % (_f(a["n"]), _f(a["cyclomatic"]["median"]),
                                               _f(a["bb_count"]["median"])))
            rows.append(cells)
    rows.append(["C lab (reference)", "re-run 2026-11-27"] +
                ["%s / %s / %s" % (_f(LAB_REFERENCE[t]["n"]), _f(LAB_REFERENCE[t]["cyclomatic_median"]),
                                   _f(LAB_REFERENCE[t]["bb_count_median"])) for t in TIERS])
    L += _table(["program", "view"] + list(TIERS), rows)
    L += ["", "Lab line: %s." % LAB_REFERENCE["source"], ""]

    L += ["## Dropped rows (no Ghidra function), per tier", ""]
    rows = []
    for d in docs:
        for view, v in d["views"].items():
            if v.get("missing"):
                continue
            g = v["groups"]
            rows.append([d["target"], view, _f(v["rows"])] +
                        ["%s of %s" % (_f(g[t]["all"]["n_dropped_no_ghidra"]), _f(g[t]["all"]["n_rows"]))
                         for t in TIERS + ("none",)] +
                        [_f(v.get("tag_tier_disagreements"))])
    L += _table(["program", "view", "rows", "GOLD", "SILVER", "BRONZE", "none", "tag/join tier disagreements"],
                rows)
    L.append("")

    for d in docs:
        L += ["## %s" % _label(d), ""]
        for view, v in d["views"].items():
            if v.get("missing"):
                L += ["### %s: no joined_functions file" % view, ""]
                continue
            L += ["### %s" % view, ""]
            for m in METRICS:
                rows = []
                for t in TIERS + ("none",):
                    a = v["groups"][t]["all"]
                    s = a[m]
                    rows.append([t, _f(a["n"]), _f(a["n_dropped_no_ghidra"])] +
                                [_f(s[k]) for k in ("min", "p25", "median", "p75", "p90", "max", "mean")] +
                                ([_pct(a["stub_share"])] if m == "cyclomatic" else []))
                head = ["tier", "n", "dropped", "min", "p25", "median", "p75", "p90", "max", "mean"]
                L += ["%s:" % SHORT[m], ""] + _table(head + (["cyclomatic = 1"] if m == "cyclomatic" else []),
                                                      rows) + [""]
            rows = []
            for t in TIERS:
                for split in ("targets", "non_targets"):
                    a = v["groups"][t][split]
                    rows.append(_split_row(t, split, a))
            L += ["targets vs non-targets (`is_non_target`):", ""] + _table(_SPLIT_HEAD, rows) + [""]
            if "by_origin" in v["groups"]["GOLD"]:
                rows = []
                for t in TIERS:
                    for o, a in v["groups"][t]["by_origin"].items():
                        rows.append(_split_row(t, o, a))
                L += ["by origin (`tiers_tagged`):", ""] + _table(_SPLIT_HEAD, rows) + [""]
                rows = []
                for t in TIERS:
                    for fl, a in v["groups"][t]["by_flag"].items():
                        rows.append(_split_row(t, fl, a))
                L += ["folded / funclet / plain (a row both folded and a funclet is in both):", ""] + \
                    _table(_SPLIT_HEAD, rows) + [""]
    return "\n".join(L).rstrip() + "\n"


_SPLIT_HEAD = ["tier", "split", "n", "dropped", "median cyclomatic", "p75 / p90 cyclomatic",
               "median basic blocks", "median decompiled lines", "cyclomatic = 1", "folded", "funclet"]


def _split_row(t, split, a):
    c = a["cyclomatic"]
    return [t, split, _f(a["n"]), _f(a["n_dropped_no_ghidra"]), _f(c["median"]),
            "%s / %s" % (_f(c["p75"]), _f(c["p90"])), _f(a["bb_count"]["median"]),
            _f(a["loc_decompiled"]["median"]), _pct(a["stub_share"]), _f(a["n_folded"]), _f(a["n_funclet"])]
