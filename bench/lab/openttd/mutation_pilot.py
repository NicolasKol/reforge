"""
mutation_pilot.py - would the cross-checks, WITH this pilot's explanation rules, still notice a wrong
oracle?  The spike's seeded faults (mutation_check.MUTATIONS) on an OpenTTD build.

    python mutation_pilot.py --release 15.3 --config P
Writes <lab>/truth/<rel>/<cfg>/truth/mutation_check.json.  For each fault: disagreements check A and B
leave unexplained by the spike's rules, and how many of those stay open after explain().  An
explanation rule that absorbs a seeded fault would show as "open after rules" near 0 for that fault.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from oracle_pdb import crosscheck as spike_cc  # noqa: E402
from oracle_pdb import mutation_check  # noqa: E402  (unchanged: MUTATIONS, mutate)
from oracle_pdb import pe_min  # noqa: E402
from bench.lab.openttd import crosscheck_pilot  # noqa: E402

LAB = crosscheck_pilot.LAB


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--config", required=True)
    args = ap.parse_args(argv)
    tdir = LAB / "truth" / args.release / args.config
    oracle = json.loads((tdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    pubs = json.loads((tdir / "truth" / "oracle_publics.json").read_text(encoding="utf-8"))
    cl = json.loads((tdir / "truth" / "oracle_classes.json").read_text(encoding="utf-8"))
    pe = pe_min.PE(tdir / "openttd.exe")
    rows = {}
    for name, fn in mutation_check.MUTATIONS.items():
        o = mutation_check.mutate(oracle, fn)
        a = spike_cc.check_exception_table(pe, o)
        b = spike_cc.check_map(pe, o, pubs, spike_cc.parse_map(tdir / "openttd.map"))
        empty_c = {"unexplained": []}
        expl, open_ = crosscheck_pilot.explain(a, b, empty_c, o, cl, [], pe)
        rows[name] = {"function ranges": len({(f["pdb"]["rva"], f["pdb"]["length"]) for f in o["functions"]}),
                      "check A unexplained (spike rules)": len(a["unexplained"]), "check B unexplained (spike rules)": len(b["unexplained"]),
                      "explained by pilot rules": expl, "open after pilot rules": len(open_)}
        print(name, rows[name]["check A unexplained (spike rules)"], rows[name]["check B unexplained (spike rules)"],
              rows[name]["open after pilot rules"], flush=True)
    (tdir / "truth" / "mutation_check.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
