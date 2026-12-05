"""Convert each tool's matches on a pair into function_pair claims (analyst side; no truth read).

    python to_claims.py <pair> <tool dir name>     e.g. 15.3P-noltcg bindiff | vt-default | ghidriff

Writes into out\\pairs\\<pair>\\<tool>\\:
  claims_headline.jsonl   route = evidence = tool name (no group falls under the grader's minimum)
  claims_breakdown.jsonl  route = tool:step, evidence = score bin
  conversion.json         counts: matches read, kept, dropped (and why), function inventories
"""
import json
import math
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from bench.harness.difftools.run import OUT, PAIR, BUILDS, MOUNTS  # noqa: E402

# Auto VT's correlator order (AutoVersionTrackingTask): an association accepted by several
# correlators is attributed to the first one in this order that holds it.
VT_ORDER = ["Exact Symbol Name Match", "Exact Data Match", "Exact Function Bytes Match",
            "Exact Function Instructions Match", "Exact Function Mnemonics Match",
            "Duplicate Function Instructions Match", "Combined Function and Data Reference Match",
            "Function Reference Match", "Data Reference Match", "Implied Match"]


def sha_of(build):
    key, folder = BUILDS[build]
    man = json.loads((MOUNTS[key] / "MANIFEST.json").read_text(encoding="utf-8"))
    if "executables" in man:  # openttd_analyst, openttd_analyst_toolsets
        entries = {e["folder"]: e for e in man["executables"]}
    else:  # controls_analyst: {"builds": {name: {...}}}; model-written set may be nested
        entries = dict(man.get("builds", {}))
        for k, v in man.items():
            if isinstance(v, dict) and k != "builds":
                entries.update({f"{k}/{n}": e for n, e in v.items() if isinstance(e, dict)})
    want = entries.get(folder, {}).get("sha256")
    got = (OUT / "builds" / build / "input.sha256").read_text().split()[0]
    if want is None and not build.startswith("smoke"):
        raise SystemExit(f"{build}: not found in {key} manifest")
    if want is not None and want != got:
        raise SystemExit(f"sha mismatch for {build}: manifest {want} vs analysed {got}")
    return got


def inventory(build, final=True):
    """final=True: the saved program's functions (Ghidra analysis + BinExport-promoted), which every tool
    works on; final=False: Ghidra's analysis alone (written before the BinExport export)."""
    fs = {}
    name = "functions_final.jsonl" if final else "functions.jsonl"
    for line in (OUT / "builds" / build / name).read_text().splitlines():
        r = json.loads(line)
        fs[r["rva"]] = r
    return fs


def sim_bin(x):
    if x is None:
        return "sim:none"
    if x >= 0.999999:
        return "sim:1.0"
    return "sim:%.1f" % (math.floor(x * 10) / 10)


def read_vt(d):
    rows = [json.loads(l) for l in (d / "matches.jsonl").read_text().splitlines() if l.strip()]
    acc = {}
    unknown = Counter()
    for r in rows:
        if r["type"] != "Function" or r["status"] != "ACCEPTED":
            continue
        k = (r["src"], r["dst"])
        rank = VT_ORDER.index(r["correlator"]) if r["correlator"] in VT_ORDER else len(VT_ORDER)
        if r["correlator"] not in VT_ORDER:
            unknown[r["correlator"]] += 1
        cur = acc.get(k)
        corrs = (cur["corrs"] if cur else set()) | {r["correlator"]}
        if cur is None or rank < cur["rank"]:
            acc[k] = {"rank": rank, "step": r["correlator"], "sim": r["sim"], "conf": r["conf"], "corrs": corrs}
        else:
            cur["corrs"] = corrs
    out = []
    for (s, t), v in acc.items():
        out.append((s, t, v["step"], sim_bin(v["sim"]),
                    {"similarity": v["sim"], "confidence": v["conf"], "correlators": sorted(v["corrs"])}))
    stats = {"vt_rows": len(rows), "vt_status": {f"{t}/{st}": n for (t, st), n in Counter((r["type"], r["status"]) for r in rows).most_common()},
             "unknown_correlators": dict(unknown)}
    return out, stats


def read_bindiff(d, base_old, base_new):
    dbs = list(d.glob("*.BinDiff"))
    if len(dbs) != 1:
        raise SystemExit(f"expected one .BinDiff in {d}, found {dbs}")
    con = sqlite3.connect(dbs[0])
    algos = dict(con.execute("select id, name from functionalgorithm"))
    out = []
    for a1, a2, sim, conf, algo in con.execute(
            "select address1, address2, similarity, confidence, algorithm from function"):
        step = algos.get(algo, f"algo{algo}").replace("function: ", "")
        out.append((a1 - base_old, a2 - base_new, step, sim_bin(sim),
                    {"similarity": sim, "confidence": conf, "conf_bin": sim_bin(conf).replace("sim", "conf")}))
    cur = con.execute("select * from metadata")
    meta = dict(zip([c[0] for c in cur.description], cur.fetchone() or ()))
    return out, {"bindiff_db": dbs[0].name, "bindiff_metadata": {k: v for k, v in meta.items()
                                                                  if not isinstance(v, bytes)}}


def read_ghidriff(d):
    f = d / "matches.jsonl"
    stage = "final"
    if not f.exists() or not f.read_text().strip():
        f, stage = d / "pre_decomp.jsonl", "pre_decomp (run did not finish)"
    rows = [json.loads(line) for line in f.read_text().splitlines()]
    # ghidriff has no score; each pair carries the single match type that made it. Evidence = whether
    # the pair is one-to-one or part of a one-to-many group (its two one_to_many hashers allow that).
    n_old = Counter(r["old"] for r in rows)
    n_new = Counter(r["new"] for r in rows)
    out = []
    for r in rows:
        ev = "one_to_one" if n_old[r["old"]] == 1 and n_new[r["new"]] == 1 else "one_to_many"
        out.append((r["old"], r["new"], r["types"][0], ev, {"types": r["types"]}))
    return out, {"ghidriff_stage": stage}


def main():
    pid, tool = sys.argv[1], sys.argv[2]
    _, old, new = PAIR[pid]
    d = OUT / "pairs" / pid / tool
    inv_old, inv_new = inventory(old), inventory(new)
    base = json.loads((OUT / "builds" / old / "summary.json").read_text())["image_base"]
    base_new = json.loads((OUT / "builds" / new / "summary.json").read_text())["image_base"]
    if tool.startswith("vt"):
        matches, stats = read_vt(d)
        tname = "ghidra_vt_" + tool.split("-", 1)[1]
    elif tool.startswith("bindiff"):
        matches, stats = read_bindiff(d, base, base_new)
        tname = "bindiff8" if tool == "bindiff" else "bindiff8_noaddrnames"
    elif tool == "ghidriff":
        matches, stats = read_ghidriff(d)
        tname = "ghidriff"
    else:
        raise SystemExit("unknown tool " + tool)
    sha_new, sha_old = sha_of(new), sha_of(old)
    drop = Counter()
    kept = []
    img_new = json.loads((OUT / "builds" / new / "summary.json").read_text())
    for a_old, a_new, step, sbin, attrs in matches:
        if tool.startswith("bindiff"):
            # BinDiff's inventory is BinExport's function list (Ghidra's functions + functions BinExport
            # promotes from undefined code + imports). Keep every pair inside the image; the grader
            # classifies starts. Only addresses outside the image (negative RVA) are dropped.
            if a_new < 0 or a_old < 0:
                drop["outside_image"] += 1
                continue
            if a_new not in inv_new or a_old not in inv_old:
                drop["kept_but_not_in_ghidra_inventory (info)"] += 1
            kept.append((a_old, a_new, step, sbin, attrs))
            continue
        # VT and ghidriff work on Ghidra's own functions; the only misses are external (import) functions,
        # whose addresses are not in the image.
        if a_new not in inv_new:
            drop["new_not_a_function_entry_in_tool_inventory"] += 1
            continue
        if a_old not in inv_old:
            drop["old_not_a_function_entry_in_tool_inventory"] += 1
            continue
        kept.append((a_old, a_new, step, sbin, attrs))
    per_new = Counter(k[1] for k in kept)
    multi = sum(1 for v in per_new.values() if v > 1)
    with open(d / "claims_headline.jsonl", "w") as fh, open(d / "claims_breakdown.jsonl", "w") as fb:
        for a_old, a_new, step, sbin, attrs in kept:
            base_claim = {"binary_sha256": sha_new, "kind": "function_pair", "address": a_new, "value": None}
            cp = {"binary_sha256": sha_old, "address": a_old}
            fh.write(json.dumps({**base_claim, "route": tname,
                                 "attrs": {"counterpart": cp, "evidence": tname, **attrs}}) + "\n")
            fb.write(json.dumps({**base_claim, "route": f"{tname}:{step}",
                                 "attrs": {"counterpart": cp, "evidence": sbin, **attrs}}) + "\n")
    conv = {"pair": pid, "tool": tool, "older": old, "newer": new, "matches_read": len(matches),
            "claims": len(kept), "dropped": dict(drop), "new_functions_with_several_counterparts": multi,
            "functions_old_tool_inventory": len(inv_old), "functions_new_tool_inventory": len(inv_new),
            "by_step": dict(Counter(k[2] for k in kept).most_common()),
            "by_bin": dict(sorted(Counter(k[3] for k in kept).items())), **stats}
    (d / "conversion.json").write_text(json.dumps(conv, indent=1))
    print(json.dumps({k: conv[k] for k in ("pair", "tool", "matches_read", "claims", "dropped",
                                            "new_functions_with_several_counterparts")}))


if __name__ == "__main__":
    main()
