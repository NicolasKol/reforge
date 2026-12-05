"""
mutation_check.py - would the cross-checks notice a wrong oracle?  Seed known faults and count.

Who calls it: a person.  python oracle_pdb/mutation_check.py <cell dir> [<cell dir> ...]
Reads:  the cell's oracle files, executable and map file.  Writes: nothing (prints a JSON table).

Each mutation changes the oracle's function ranges in memory the way a plausible bug would
(an end read as inclusive, a start off by one, ...) and re-runs check A (exception directory and
bytes) and check B (map file).  A check that reports no additional unexplained disagreement for a
mutation cannot protect against that fault.
"""
import copy
import json
import sys
from pathlib import Path

from oracle_pdb import crosscheck  # noqa: E402
from oracle_pdb import pe_min  # noqa: E402

MUTATIONS = {
    "none (control)": lambda rva, length: (rva, length),
    "end one byte short (inclusive end written as exclusive)": lambda rva, length: (rva, length - 1),
    "end one byte long (exclusive end read as inclusive, then +1)": lambda rva, length: (rva, length + 1),
    "start one byte late": lambda rva, length: (rva + 1, length - 1),
    "whole range shifted by 16 bytes": lambda rva, length: (rva + 16, length),
}


def mutate(oracle, fn):
    o = copy.deepcopy(oracle)
    for f in o["functions"]:
        if not f["ranges"]:
            continue
        rva, length = fn(f["pdb"]["rva"], f["pdb"]["length"])
        f["pdb"]["rva"], f["pdb"]["length"] = rva, length
        f["ranges"] = [{"low": hex(rva), "high": hex(rva + length)}] if length > 0 else []
    o["functions"] = [f for f in o["functions"] if f["ranges"]]
    return o


def main():
    out = {}
    for cell in sys.argv[1:]:
        cdir = Path(cell)
        program = json.loads((cdir / "build_receipt.json").read_text(encoding="utf-8"))["job"]["program"]
        oracle = json.loads((cdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
        pubs = json.loads((cdir / "truth" / "oracle_publics.json").read_text(encoding="utf-8"))
        pe = pe_min.PE(cdir / (program + ".exe"))
        mp = crosscheck.parse_map(cdir / (program + ".map"))
        rows = {}
        for name, fn in MUTATIONS.items():
            o = mutate(oracle, fn)
            a = crosscheck.check_exception_table(pe, o)
            b = crosscheck.check_map(pe, o, pubs, crosscheck.parse_map(cdir / (program + ".map")))
            rows[name] = {"function ranges": len({(f["pdb"]["rva"], f["pdb"]["length"]) for f in o["functions"]}),
                          "check A unexplained": len(a["unexplained"]), "check B unexplained": len(b["unexplained"])}
        out[cdir.parent.name + "/" + cdir.name] = rows
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
