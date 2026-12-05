"""
split_changed.py - HARNESS, not a tool (TOOL_LOOP §27). Truth-free split of function_pair claims into the pairs whose
code differs and the pairs whose code is the same, so the changed-only slice can be graded on its own.

A claim (new address b, counterpart a) is **changed** when both addresses are extracted function starts and the masked
code hash of b in the newer build differs from the masked code hash of a in the older build (match.Side.hmask, the
same hash the frozen matcher's H step uses). It is **unchanged** when the two hashes are equal. A claim with an address
that is not an extracted function start is counted as "not_a_start" and written to neither file.

    python split_changed.py <analyst dir> OLDFOLDER NEWFOLDER <claims.jsonl> [<claims.jsonl> ...]

Writes <claims>_changed.jsonl next to each input (claims copied byte for byte, order kept) and prints, per file, the
counts per route for changed / unchanged / not_a_start. Reads only the analyst executables' extraction caches.
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path
from targets.lab import lab_root

HERE = Path(__file__).resolve().parent
from funcmatch_msvc import extract  # noqa: E402
from funcmatch_msvc import match  # noqa: E402

CACHE = lab_root() / "tool_loop" / "cache"


def main(argv):
    an, old, new = Path(argv[0]), argv[1], argv[2]
    dA = extract.load_or_extract(an / old / "target.exe", CACHE)
    dB = extract.load_or_extract(an / new / "target.exe", CACHE)
    A, B = match.Side(dA, "A"), match.Side(dB, "B")
    out = {}
    for c in argv[3:]:
        p = Path(c)
        lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        cnt = collections.Counter()
        by_route = collections.defaultdict(collections.Counter)
        keep = []
        for l in lines:
            r = json.loads(l)
            if r.get("kind") != "function_pair":
                cnt["other_kind"] += 1
                continue
            if r["binary_sha256"] != dB["meta"]["sha256"] or r["attrs"]["counterpart"]["binary_sha256"] != dA["meta"]["sha256"]:
                raise SystemExit("%s: claim on another build pair" % p.name)
            b, a = r["address"], r["attrs"]["counterpart"]["address"]
            if a not in A.hmask or b not in B.hmask:
                cls = "not_a_start"
            elif A.hmask[a] != B.hmask[b]:
                cls = "changed"
                keep.append(l)
            else:
                cls = "unchanged"
            cnt[cls] += 1
            by_route[r["route"]][cls] += 1
        dst = p.with_name(p.stem + "_changed.jsonl")
        dst.write_text("".join(l + "\n" for l in keep), encoding="utf-8")
        rec = {"file": p.name, "claims": len(lines), "counts": dict(cnt),
               "by_route": {k: dict(v) for k, v in sorted(by_route.items())},
               "small_complement_routes": sorted(k for k, v in by_route.items()
                                                 if v["changed"] >= 25 and 0 < v["unchanged"] + v["not_a_start"] < 25),
               "written": dst.name}
        out[p.name] = rec
        print(json.dumps(rec))
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
