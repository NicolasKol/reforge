"""Render every measured table of the diff-tool evaluation from files on disk (no typing by hand).

    python report.py > reports/pilot_difftools/tables_difftools.md

Reads out\\CONSULTATIONS.jsonl, each pair/tool's grade_*.json, conversion.json, meta.json,
host_mem.json, and each build's summary.json / meta.json. The lab matcher's figures are copied from
reports/pilot_tools/TOOL_LOOP.md / tables*.md (consultation numbers of that session).
"""
import json
import sys
from pathlib import Path

from bench.harness.difftools.run import OUT, PAIRS

NL = chr(10)

TOOLS = [("vt-default", "Ghidra VT (auto, defaults)"), ("vt-heap8g", "Ghidra VT (auto, defaults, 8 GB heap; new config 2026-12-02)"), ("vt-aggressive", "Ghidra VT (auto, aggressive)"),
         ("bindiff", "BinDiff 8 (as shipped)"),
         ("bindiff-noaddrnames", "BinDiff 8 (address-derived names neutralised)"), ("ghidriff", "ghidriff 1.0.0 (substitute for Diaphora)")]

# lab matcher, from reports/pilot_tools/tables*.md: (claims, right, wrong, other, coverage, denominator, consultation)
MATCHER = {
    "15.2P-15.3P": [("matcher, all steps", 24458, 24303, 2, 133, 97.6, 24911, "#22"),
                    ("matcher, no order step", 20670, 20229, 0, 114, 81.2, 24911, "#23")],
    "15.3P-rebuild": [("matcher, all steps", 24475, 24442, 0, 28, 97.6, 24912, "#123"),
                      ("matcher, no order step", 20716, 20516, 0, 17, 81.9, 24912, "#124")],
    "rebuild-renamed": [("matcher, all steps", 24373, 24325, 0, 43, 97.2, 24912, "#131"),
                        ("matcher, no order step", 19663, 19414, 0, 28, 77.5, 24912, "#132")],
    "15.3P-noltcg": [("matcher, all steps", 12480, 11257, 432, 791, 50.3, 22383, "#56"),
                     ("matcher, no order step", 12143, 10213, 399, 662, 45.6, 22383, "#57")],
    "15.3P-Piltcg": [("matcher, all steps", 17647, 16674, 275, 698, 57.7, 28880, "#107"),
                     ("matcher, no order step", 15017, 13505, 235, 550, 46.8, 28880, "#108")],
    "15.3P-Od": [("matcher, all steps", 6002, 5337, 85, 576, 17.3, 30794, "#74"),
                 ("matcher, no order step", 5917, 4865, 63, 427, 15.8, 30794, "#75")],
    "15.3P-16.0RC1": [("matcher, all steps", 17640, 14732, 1202, 1706, 72.1, 20438, "#99"),
                      ("matcher, no order step", 14157, 11731, 487, 1202, 57.4, 20438, "#100")],
}


def load(p):
    return json.loads(p.read_text()) if p.exists() else None


def counts(g):
    r = sum(v for k, v in g.items() if k.startswith("RIGHT") and isinstance(v, int))
    w = sum(v for k, v in g.items() if k.startswith("WRONG") and isinstance(v, int))
    o = sum(v for k, v in g.items() if not k.startswith(("RIGHT", "WRONG")) and isinstance(v, int))
    return r, w, o


def pct(a, b):
    return "%.2f" % (100 * a / b) if b else "-"


def cons_no(pid, tool, which):
    log = OUT / "CONSULTATIONS.jsonl"
    if not log.exists():
        return "-"
    for line in log.read_text().splitlines():
        r = json.loads(line)
        if r["pair"] == pid and r["tool"] == tool and r["which"] == which:
            return "D%d" % r["n"]
    return "-"


def headline(pid):
    print("| tool | claims | right | wrong | other | wrong % | coverage | denominator | consultation | run time | peak RSS |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for tool, label in TOOLS:
        d = OUT / "pairs" / pid / tool
        g = load(d / "grade_headline.json")
        meta = load(d / "meta.json") or {}
        if g is None:
            if d.exists():
                print(f"| {label} | not graded | | | | | | | | {meta.get('wall_s', '-')} s | {meta.get('rss_peak_mb', '-')} MB |")
            continue
        k = g["kinds"]["function_pair"]
        r, w, o = counts(k["grades"])
        den = k["denominator"]
        cov = 100 * den["of_these_paired_right"] / den["functions"]
        ng = k.get("not_graded_small_groups", 0)
        print(f"| {label} | {k['claims']}{' (' + str(ng) + ' ungraded)' if ng else ''} | {r} | {w} | {o} | "
              f"{pct(w, r + w)} | {cov:.1f} % | {den['functions']} | {cons_no(pid, tool, 'headline')} | "
              f"{meta.get('wall_s', '-')} s | {meta.get('rss_peak_mb', '-')} MB |")
    for label, c, r, w, o, cov, den, n in MATCHER.get(pid, []):
        print(f"| lab {label} | {c} | {r} | {w} | {o} | {pct(w, r + w)} | {cov} % | {den} | {n} (tool loop) | | |")


def loose(pid):
    rows = []
    for tool, label in TOOLS:
        g = load(OUT / "pairs" / pid / tool / "grade_headline.json")
        if not g:
            continue
        k = g["kinds"]["function_pair"]
        lz = k.get("loose")
        if not lz:
            continue
        gr = lz.get("grades", lz)
        r, w, o = counts(gr)
        den = lz.get("denominator", {})
        cov = f"{100 * den['of_these_paired_right'] / den['functions']:.1f} % of {den['functions']}" if den else "-"
        rows.append(f"| {label} | {r} | {w} | {o} | {pct(w, r + w)} | {cov} |")
    if rows:
        print("\nLoose identity (grader's `loose` block):\n")
        print("| tool | right (loose) | wrong | other | wrong % | coverage (loose denominator) |\n|---|---:|---:|---:|---:|---:|")
        print("\n".join(rows))


def origins(pid):
    rows, cols = [], None
    for tool, label in TOOLS:
        g = load(OUT / "pairs" / pid / tool / "grade_headline.json")
        if not g:
            continue
        bo = g["kinds"]["function_pair"]["denominator"].get("by_origin") or {}
        if not isinstance(bo, dict) or not bo:
            continue
        cols = cols or sorted(bo)
        cells = []
        for c in cols:
            v = bo.get(c) or {}
            n, r = v.get("functions"), v.get("paired_right")
            cells.append(f"{100 * r / n:.1f} % of {n}" if n else "-")
        rows.append(f"| {label} | " + " | ".join(cells) + " |")
    if rows:
        print(NL + "Coverage by origin class of the newer build's functions:" + NL)
        print("| tool | " + " | ".join(cols) + " |" + NL + "|---|" + "---:|" * len(cols))
        print(NL.join(rows))


def breakdown(pid):
    for tool, label in TOOLS:
        g = load(OUT / "pairs" / pid / tool / "grade_breakdown.json")
        if g is None:
            continue
        k = g["kinds"]["function_pair"]
        print(f"\n**{label}: by matching step** ({cons_no(pid, tool, 'breakdown')}; "
              f"{k.get('not_graded_small_groups', 0)} claims in groups under 25 not graded)\n")
        print("| step | right | wrong | other | wrong % |\n|---|---:|---:|---:|---:|")
        for route, gr in sorted(k.get("by_route", {}).items(), key=lambda x: -sum(v for v in x[1].values() if isinstance(v, int))):
            r, w, o = counts(gr)
            print(f"| {route.split(':', 1)[1] if ':' in route else route} | {r} | {w} | {o} | {pct(w, r + w)} |")
        print(f"\n**{label}: by score bin**\n")
        print("| bin | right | wrong | other | wrong % |\n|---|---:|---:|---:|---:|")
        for ev, gr in sorted(k.get("by_evidence", {}).items()):
            r, w, o = counts(gr)
            print(f"| {ev} | {r} | {w} | {o} | {pct(w, r + w)} |")
        gc = load(OUT / "pairs" / pid / tool / "grade_confidence.json")
        if gc:
            kc = gc["kinds"]["function_pair"]
            print(f"\n**{label}: by BinDiff confidence bin** ({cons_no(pid, tool, 'confidence')})\n")
            print("| confidence | right | wrong | other | wrong % |\n|---|---:|---:|---:|---:|")
            for route, gr in sorted(kc.get("by_route", {}).items()):
                r, w, o = counts(gr)
                print(f"| {route.split(':', 1)[1]} | {r} | {w} | {o} | {pct(w, r + w)} |")


def builds():
    print("| build | Ghidra analysis: functions | + BinExport-promoted = final inventory | true starts (grader) | "
          "final inventory: right function starts (recall) | analysis wall time | peak RSS | host free min |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for b in sorted({p[1] for p in PAIRS} | {p[2] for p in PAIRS}):
        d = OUT / "builds" / b
        s = load(d / "summary.json")
        m = load(d / "meta.json") or {}
        h = load(d / "host_mem.json") or {}
        if not s:
            print(f"| {b} | not analysed | | | | | | |")
            continue
        fin = d / "functions_final.jsonl"
        nfin = len(fin.read_text().splitlines()) if fin.exists() else "-"
        gi = load(d / "grade_inventory_final.json")
        true_n, right = "-", "-"
        if gi:
            true_n = sum(gi["oracle_distinct_function_starts_by_origin"].values())
            g = gi["kinds"]["function_start"]["grades"]
            right = g.get("RIGHT_FUNCTION_START", 0)
            right = f"{right} ({100 * right / true_n:.1f} %)"
        print(f"| {b} | {s['functions']} | {nfin} | {true_n} | {right} | {m.get('wall_s', '-')} s | "
              f"{m.get('rss_peak_mb', '-')} MB | {h.get('free_gb_min', '-')} GB |")


def conversions():
    print("| pair | tool | matches read | claims | dropped (not a function entry in the tool's inventory) | new functions with >1 counterpart | stage |")
    print("|---|---|---:|---:|---|---:|---|")
    for pid, _, _ in PAIRS:
        for tool, label in TOOLS:
            c = load(OUT / "pairs" / pid / tool / "conversion.json")
            if c:
                print(f"| {pid} | {label} | {c['matches_read']} | {c['claims']} | {c['dropped'] or 0} | "
                      f"{c['new_functions_with_several_counterparts']} | {c.get('ghidriff_stage', '')} |")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    print("# Diff-tool evaluation: generated tables\n")
    print("_Generated by `bench/harness/difftools/report.py`. All tool rows are measured "
          "(grader consultations D<n>, listed in `lab-corpus/diff_tools/out/CONSULTATIONS.jsonl`); "
          "lab matcher rows are measured by the tool-loop session (#<n>)._\n")
    print("## Builds: shared Ghidra 12.0.3 analysis\n")
    builds()
    print("\n## Claim conversion\n")
    conversions()
    for pid, old, new in PAIRS:
        print(f"\n## {pid}: {old} → {new}\n")
        headline(pid)
        origins(pid)
        if pid == "15.3P-16.0RC1":
            loose(pid)
        breakdown(pid)


if __name__ == "__main__":
    main()
