"""Why does a tool miss a true function start? Tabulate against how the function is referenced.

For every true function, the debug build's disassembly (objdump) says whether
its entry is the target of a direct call, only of a direct jump from another
function (tail call), or of neither (reached through a pointer, or the
program entry's `main` argument). That is crossed with whether each arm
lists a function at the entry.

Also prints the few cases the summary tables only count: invented starts,
bodies that differ between Ghidra versions, and functions whose missing
bytes are not padding.

Usage: explain_misses.py --list <binlist> --results <results>
Reads <results>/grade/truth_rows.csv and claim_rows.csv (run grade.py first).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from funcjudge_gcc import calls as call_oracle  # noqa: E402
from adapters.ghidra_inventory.common import LAB_ROOT, read_binlist, split_rel  # noqa: E402
from funcjudge_gcc.truth import load_truth  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--results", required=True)
    a = ap.parse_args()
    g = Path(a.results) / "grade"
    rows = list(csv.DictReader(open(g / "truth_rows.csv", encoding="utf-8")))
    found = {(r["arm"], r["program"], r["level"], int(r["entry"])): r["found"] == "True" for r in rows}
    arms = [x for x in ["unwind", "ghidra-old", "ghidra-new", "rea"] if any(k[0] == x for k in found)]

    ref_kind = {}
    names = {}
    eligible = Counter()
    for rel in read_binlist(a.list):
        program, level = split_rel(rel)
        t = load_truth(LAB_ROOT, program, level)
        co = call_oracle.build(t, LAB_ROOT / program / level / "debug" / "bin" / program)
        called = set(co.outside_callers)
        jumped = set()
        for e in co.per_function.values():
            called |= e.calls
            jumped |= e.tail_jumps
        for f in t.functions:
            k = "direct call" if f.entry in called else "direct jump only (tail call)" if f.entry in jumped else "no direct reference"
            ref_kind[(program, level, f.entry)] = k
            names[(program, level, f.entry)] = f.name
        jf = LAB_ROOT / program / level / "stripped" / "join_oracles_ghidra" / "joined_functions.jsonl"
        for line in jf.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("eligible_for_gold"):
                eligible[level] += 1

    print("## True functions by how their entry is referenced, and whether each arm lists them\n")
    tab = defaultdict(Counter)
    for (program, level, entry), k in ref_kind.items():
        tab[k]["n"] += 1
        for arm in arms:
            tab[k][arm] += found[(arm, program, level, entry)]
    print("| reference to the entry in the debug build | true functions | " + " | ".join(arms) + " |")
    print("|---|---|" + "---|" * len(arms))
    for k, c in sorted(tab.items()):
        print(f"| {k} | {c['n']} | " + " | ".join(str(c[x]) for x in arms) + " |")

    print("\n## Names of functions without a direct reference (most frequent)\n")
    nm = Counter(names[k] for k, v in ref_kind.items() if v == "no direct reference")
    print(", ".join(f"`{n}` ×{c}" for n, c in nm.most_common(14)), f"… ({len(nm)} distinct names)")
    per_level = Counter()
    for (program, level, entry), v in ref_kind.items():
        if v == "no direct reference" and names[(program, level, entry)] == "main":
            per_level[level] += found.get(("ghidra-new", program, level, entry), False)
    print("\n`main` listed by the newer Ghidra, per level (of 15 programs each):", dict(sorted(per_level.items())))

    print("\n## Functions whose missing bytes are not all padding\n")
    print("| arm | program | level | function | true bytes | tool bytes | missing | of these padding |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r["arm"] in arms and r["has_extent"] == "True" and r["exact_ignoring_padding"] != "True":
            print(f"| {r['arm']} | {r['program']} | {r['level']} | {r['name']} | {r['truth_bytes']} | {r['tool_bytes']} | {r['missing']} | {r['missing_padding']} |")

    print("\n## Claimed starts that are not function entries (fragments and interior addresses)\n")
    print("| arm | program | level | address | class | name given by the tool | bytes | symbol source label |")
    print("|---|---|---|---|---|---|---|---|")
    for r in csv.DictReader(open(g / "claim_rows.csv", encoding="utf-8")):
        if r["arm"] in arms and r["class"] in ("dwarf_fragment", "dwarf_interior", "other_exec"):
            print(f"| {r['arm']} | {r['program']} | {r['level']} | {int(r['address']):#x} | {r['class']} | {r['name']} | {r['bytes']} | {r.get('label_symbol_source', '')} |")

    print("\n## Control total: join rows flagged eligible_for_gold in the stored join, per level\n")
    print(dict(sorted(eligible.items())), "total", sum(eligible.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
