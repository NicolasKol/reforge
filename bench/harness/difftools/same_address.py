"""Trivial same-address baseline (review C3), analyst-side.

    python same_address.py <pair> [...]

A claim for every function entry of the newer build's final Ghidra inventory whose RVA is also a function entry
in the older build's final inventory, paired with that same RVA. Uses no tool output. Writes
out\\pairs\\<pair>\\same-address\\claims_headline.jsonl and conversion.json.
"""
import json
import sys

from bench.harness.difftools.run import OUT, PAIR
from bench.harness.difftools.to_claims import inventory, sha_of


def main():
    for pid in sys.argv[1:]:
        _, old, new = PAIR[pid]
        inv_old, inv_new = inventory(old), inventory(new)
        sha_new, sha_old = sha_of(new), sha_of(old)
        d = OUT / "pairs" / pid / "same-address"
        d.mkdir(parents=True, exist_ok=True)
        both = sorted(set(inv_new) & set(inv_old))
        with open(d / "claims_headline.jsonl", "w", encoding="utf-8", newline="\n") as fh:
            for a in both:
                fh.write(json.dumps({"binary_sha256": sha_new, "kind": "function_pair", "address": a, "value": None,
                                     "route": "same_address",
                                     "attrs": {"counterpart": {"binary_sha256": sha_old, "address": a},
                                               "evidence": "same_address"}}) + "\n")
        conv = {"pair": pid, "tool": "same-address", "claims": len(both),
                "functions_old_tool_inventory": len(inv_old), "functions_new_tool_inventory": len(inv_new)}
        (d / "conversion.json").write_text(json.dumps(conv, indent=1), encoding="utf-8", newline="\n")
        print(json.dumps(conv))


if __name__ == "__main__":
    main()
