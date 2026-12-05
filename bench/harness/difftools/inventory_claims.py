"""function_start claims for one build's final function inventory (the one every tool works on).

    python inventory_claims.py <build>   -> out/builds/<build>/claims_inventory_final.jsonl

Route: `ghidra` for functions Ghidra's default analysis made, `binexport_promoted` for those the BinExport
exporter added; evidence splits thunks. One consultation gives the precision of both parts and the recall
of the whole against the build's true function starts.
"""
import json
import sys

from bench.harness.difftools.run import OUT
from bench.harness.difftools.to_claims import inventory, sha_of


def main():
    b = sys.argv[1]
    sha = sha_of(b)
    ghidra = inventory(b, final=False)
    final = inventory(b, final=True)
    with open(OUT / "builds" / b / "claims_inventory_final.jsonl", "w", newline="\n") as f:
        for rva, r in sorted(final.items()):
            route = "ghidra" if rva in ghidra else "binexport_promoted"
            ev = "thunk" if r["thunk"] else "function"
            f.write(json.dumps({"binary_sha256": sha, "kind": "function_start", "address": rva, "value": None,
                                "route": route, "attrs": {"extent_end": rva + r["size"], "evidence": ev}}) + "\n")
    print(b, len(ghidra), len(final))


if __name__ == "__main__":
    main()
