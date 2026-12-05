"""
claims_pairs_godot.py - analyst side: the baseline function_pair claims between two Godot builds.

    python claims_pairs_godot.py <old claims.jsonl> <new claims.jsonl> <out.jsonl>

Reads only two claims files written by claims_pilot.run on analyst copies (no truth).  Rule (the pilot's
pairs_pilot pairing rule, unchanged): a function_name claim value that occurs exactly once in each file
pairs the two addresses.  Claims are written in tool_loop.run_loop.pair_claim's shape:
  {binary_sha256: <new>, kind: function_pair, address: <new RVA>, value: null, route: "vslot-name",
   attrs: {evidence: "same vslot name", counterpart: {binary_sha256: <old>, address: <old RVA>}}}
"""
import collections
import json
import sys


def load(p):
    rows = [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]
    sha = {r["binary_sha256"] for r in rows}
    assert len(sha) == 1, p
    names = collections.defaultdict(list)
    for r in rows:
        if r["kind"] == "function_name" and r.get("value"):
            names[r["value"]].append(r["address"])
    return sha.pop(), {n: a[0] for n, a in names.items() if len(a) == 1}


def main(old_p, new_p, out_p):
    so, a = load(old_p)
    sn, b = load(new_p)
    n = 0
    with open(out_p, "w", encoding="utf-8") as f:
        for name in sorted(set(a) & set(b)):
            f.write(json.dumps({"binary_sha256": sn, "kind": "function_pair", "address": int(b[name]), "value": None,
                                "route": "vslot-name", "attrs": {"evidence": "same vslot name",
                                                                  "counterpart": {"binary_sha256": so, "address": int(a[name])}}}) + "\n")
            n += 1
    print("old names %d, new names %d, pair claims %d -> %s" % (len(a), len(b), n, out_p))


if __name__ == "__main__":
    main(*sys.argv[1:4])
