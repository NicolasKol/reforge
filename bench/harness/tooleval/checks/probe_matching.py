"""Feasibility probe for REA's cross-build function matching (not a scored experiment).

One `rea mcp` process, no model. For each of two binaries: open_binary,
list_procedures, and per non-external function procedure_info plus read_bytes
over every body range; close_binary. Then match_native_functions over the two
inventories with those observations.

Usage: probe_matching.py <left binary> <right binary> <out.json>
Prints how many groups land in each state and, for `matched` pairs, whether the
two addresses are equal (meaningful only when both files share one layout,
as a debug build and its stripped copy do).
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from adapters.rea.mcp_client import McpStdio, payload  # noqa: E402


def collect(c: McpStdio, binary: str):
    def call(name, args):
        r = c.call(name, args)
        p = payload(r)
        if r.get("isError"):
            raise RuntimeError(f"{name}: {json.dumps(p)[:800]}")
        return p
    call("open_binary", {"path": binary, "provider_id": "ghidra"})
    inv = call("list_procedures", {})
    obs, n_bytes_reads = [], 0
    for row in inv["normalized_result"]:
        if row["procedure"]["external"]:
            continue
        info = call("procedure_info", {"procedure": row["address"]})
        obs.append(info)
        body = info["normalized_result"]["body"]
        if body.get("available"):
            for r in body["ranges"]:
                length = int(r["end"], 16) - int(r["start"], 16) + 1   # REA body ends are inclusive
                obs.append(call("read_bytes", {"address": r["start"], "length": length}))
                n_bytes_reads += 1
    call("close_binary", {})
    return inv, obs, n_bytes_reads


def main() -> int:
    left, right, out = sys.argv[1:4]
    env = dict(os.environ)
    env.pop("REA_GHIDRA_CHECKPOINT_DIR", None)
    c = McpStdio(["rea", "mcp"], env=env, stderr_path=out + ".stderr")
    c.initialize()
    t0 = time.time()
    li, lo, ln = collect(c, left)
    ri, ro, rn = collect(c, right)
    t1 = time.time()
    # Complete records inline exceed the server's input allowance (1024 elements, measured);
    # the records are retained in the session, so they are passed by reference.
    ref = lambda ev: {"kind": "retained-evidence", "evidence_id": ev["evidence_id"]}  # noqa: E731
    r = c.call("match_native_functions", {"left": ref(li), "right": ref(ri),
                                          "left_observations": [ref(e) for e in lo],
                                          "right_observations": [ref(e) for e in ro], "detail": "complete"})
    p = payload(r)
    Path(out).write_text(json.dumps(p, indent=1), encoding="utf-8")
    print(f"collect {t1 - t0:.1f}s, match {time.time() - t1:.1f}s, isError={r.get('isError')}")
    print(f"left: {len(li['normalized_result'])} procedures, {len(lo)} observations ({ln} byte reads); "
          f"right: {len(ri['normalized_result'])} procedures, {len(ro)} observations ({rn} byte reads)")
    if r.get("isError"):
        print(json.dumps(p)[:3000])
        c.close()
        return 1
    n = p["normalized_result"]
    print("record: confidence", p["confidence"], "| authority", p["authority"])
    print("normalized_result keys:", list(n.keys()))
    for k, v in n.items():
        if not isinstance(v, list):
            print(f"  {k}: {json.dumps(v)[:500]}")
    groups = next((v for k, v in n.items() if isinstance(v, list) and v and isinstance(v[0], dict) and "state" in v[0]), [])
    print("groups:", len(groups))
    states = Counter(g["state"] for g in groups)
    print("states:", dict(states))
    if groups:
        print("first group:", json.dumps(groups[0])[:1200])
    reasons, same_addr = Counter(), Counter()
    for g in groups:
        if g["state"] != "matched":
            continue
        reasons[json.dumps(g.get("basis") or g.get("reason") or g.get("evidence_kind") or g.get("matched_by"))[:80]] += 1
        la = [m.get("address") for m in g.get("left", [])] if isinstance(g.get("left"), list) else [(g.get("left") or {}).get("address")]
        ra = [m.get("address") for m in g.get("right", [])] if isinstance(g.get("right"), list) else [(g.get("right") or {}).get("address")]
        same_addr[la == ra] += 1
    print("matched by:", dict(reasons))
    print("matched pairs with equal addresses on both sides:", dict(same_addr))
    print("limitations:", [l[:200] for l in p.get("limitations", [])][:8])
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
