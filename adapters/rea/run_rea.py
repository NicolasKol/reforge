"""REA arm: run REA's native operations on a list of binaries.

Two routes, both without a language model:

  1. `rea inspect-elf-unwind-ranges` (one-shot CLI; needs no disassembler).
  2. One scripted MCP stdio session per binary against `rea mcp`, through the
     Ghidra provider: open_binary, binary_overview, list_procedures, then for
     every non-external procedure procedure_info, analyze_function
     (detail "complete"), procedure_callers and procedure_callees; close_binary.
     The session is used instead of one-shot commands because each one-shot
     command pays Ghidra's import again (see the report, Part 2).

Per binary, under <out>/<program>/<level>/:

    unwind.json            the complete Evidence record of route 1
    overview.json          Evidence of binary_overview
    procedures.json        Evidence of list_procedures
    evidence.jsonl.gz      one line per function: the four complete Evidence records
    functions.jsonl        one line per function: the fields the grader reads,
                           copied verbatim from those records (no conversion)
    meta.json              hashes, versions, timings, errors

Nothing here converts an address or interprets a label; that is the adapter's
job in the grader.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from adapters.ghidra_inventory.common import LAB_ROOT, now_iso, read_binlist, sha256_file, split_rel, write_json  # noqa: E402
from adapters.rea.mcp_client import McpError, McpStdio, payload  # noqa: E402

PER_FUNCTION_TOOLS = ["procedure_info", "analyze_function", "procedure_callers", "procedure_callees"]


def run_unwind(binary: Path, out: Path) -> dict:
    t0 = time.time()
    r = subprocess.run(["rea", "inspect-elf-unwind-ranges", str(binary), "--limit", "4096", "--json"],
                       capture_output=True, text=True, timeout=300)
    info = {"seconds": round(time.time() - t0, 2), "exit_code": r.returncode}
    if r.returncode != 0:
        info["error"] = (r.stdout + r.stderr)[-2000:]
        return info
    ev = json.loads(r.stdout)
    (out / "unwind.json").write_text(json.dumps(ev, indent=1) + "\n", encoding="utf-8")
    page = ev["normalized_result"]["page"]
    info.update({"ranges": page["returned"], "total": page["total"], "next_offset": page["next_offset"]})
    return info


def project(address: str, recs: dict) -> dict:
    """The fields the grader reads, verbatim."""
    info = recs.get("procedure_info") or {}
    dossier = recs.get("analyze_function") or {}
    n_info = info.get("normalized_result") or {}
    n_dos = dossier.get("normalized_result") or {}
    api = n_dos.get("native_api") or {}
    return {
        "address": address,
        "name": n_info.get("name"),
        "symbol": n_info.get("symbol"),
        "classification": n_info.get("classification"),
        "body": n_info.get("body"),                     # ranges with INCLUSIVE ends, as REA reports them
        "length": n_info.get("length"),
        "basicblock_count": n_info.get("basicblock_count"),
        "signature": n_info.get("signature"),
        "n_locals": len(n_info.get("locals") or []),
        "info_confidence": info.get("confidence"),
        "info_authority": info.get("authority"),
        "info_limitations": info.get("limitations"),
        "dossier_confidence": dossier.get("confidence"),
        "dossier_relationship_coverage": dossier.get("relationship_coverage"),
        "dossier_limitations": n_dos.get("limitations"),
        "dossier_body": (n_dos.get("procedure") or {}).get("body"),
        "facet_availability": n_dos.get("facet_availability"),
        "callers": [c.get("address") for c in n_dos.get("callers") or []],
        "callees": [c.get("address") for c in n_dos.get("callees") or []],
        "unresolved_calls": n_dos.get("unresolved_calls"),
        "n_basic_blocks": len(n_dos.get("basic_blocks") or []),
        "native_api": None if not api else {
            "available": api.get("available"),
            "reason": api.get("reason"),
            "signature_source": api.get("signature_source"),
            "calling_convention": api.get("calling_convention"),
            "return_type": api.get("return_type") and {k: api["return_type"].get(k) for k in ("data_type", "size_bytes", "confidence")},
            "parameters": [{k: p.get(k) for k in ("ordinal", "data_type", "size_bytes", "storage", "confidence")}
                           for p in api.get("parameters") or []],
            "n_jump_tables": len(api.get("jump_tables") or []),
        },
        "callers_op": {"result": (recs.get("procedure_callers") or {}).get("normalized_result"),
                       "relationship_coverage": (recs.get("procedure_callers") or {}).get("relationship_coverage")},
        "callees_op": {"result": (recs.get("procedure_callees") or {}).get("normalized_result"),
                       "relationship_coverage": (recs.get("procedure_callees") or {}).get("relationship_coverage")},
    }


def run_session(binary: Path, out: Path) -> dict:
    info: dict = {"errors": []}
    env = dict(os.environ)
    env.pop("REA_GHIDRA_CHECKPOINT_DIR", None)   # fresh import: no retained state
    t0 = time.time()
    c = McpStdio(["rea", "mcp"], env=env, stderr_path=str(out / "mcp_server.stderr"))
    try:
        init = c.initialize()
        info["server"] = init.get("serverInfo")
        info["protocol"] = init.get("protocolVersion")

        def call(name, args):
            r = c.call(name, args)
            p = payload(r)
            if r.get("isError") or not isinstance(p, dict):
                raise McpError(f"{name} {args}: {json.dumps(p)[:1500]}")
            return p

        call("open_binary", {"path": str(binary), "provider_id": "ghidra"})
        t1 = time.time()
        procs = call("list_procedures", {})
        info["first_query_seconds"] = round(time.time() - t1, 1)   # import + auto-analysis + bridge start
        (out / "procedures.json").write_text(json.dumps(procs, indent=1) + "\n", encoding="utf-8")
        overview = call("binary_overview", {})
        (out / "overview.json").write_text(json.dumps(overview, indent=1) + "\n", encoding="utf-8")

        rows = procs["normalized_result"]
        info["procedures_listed"] = len(rows)
        info["provider"] = procs.get("provider")
        info["analysis_profile_digest"] = (procs.get("analysis_profile") or {}).get("digest")
        info["producer"] = ((procs.get("analysis_profile") or {}).get("parameters") or {}).get("producer")
        local = [r for r in rows if not r["procedure"]["external"]]
        info["procedures_non_external"] = len(local)

        t2 = time.time()
        with gzip.open(out / "evidence.jsonl.gz", "wt", encoding="utf-8") as raw, \
                open(out / "functions.jsonl", "w", encoding="utf-8") as proj:
            for row in local:
                addr = row["address"]
                recs = {}
                for tool in PER_FUNCTION_TOOLS:
                    args = {"procedure": addr}
                    if tool == "analyze_function":
                        args["detail"] = "complete"
                    try:
                        recs[tool] = call(tool, args)
                    except McpError as e:
                        recs[tool] = None
                        info["errors"].append({"address": addr, "tool": tool, "error": str(e)[:1500]})
                raw.write(json.dumps({"address": addr, **recs}) + "\n")
                proj.write(json.dumps(project(addr, recs), sort_keys=True) + "\n")
        info["per_function_seconds_total"] = round(time.time() - t2, 1)
        t3 = time.time()
        call("close_binary", {})
        info["close_seconds"] = round(time.time() - t3, 1)
    except McpError as e:
        info["errors"].append({"fatal": str(e)[:3000]})
    finally:
        info["server_exit_code"] = c.close()
        info["session_seconds"] = round(time.time() - t0, 1)
    return info


def analyse(rel: str, out_root: Path, force: bool) -> dict:
    program, level = split_rel(rel)
    binary = LAB_ROOT / rel
    out = out_root / program / level
    if (out / "meta.json").exists() and not force:
        return {"status": "cached"}
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "arm": out_root.name, "binary_rel": rel, "binary_path": str(binary),
        "binary_sha256": sha256_file(binary),
        "rea_version_env": os.environ.get("REA_VERSION"),
        "ghidra_version_env": os.environ.get("GHIDRA_VERSION"),
        "node_version": subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip(),
    }
    meta["unwind"] = run_unwind(binary, out)
    meta["session"] = run_session(binary, out)
    # The unwind reader is ELF-only; its refusal of another format is recorded, not fatal.
    meta["unwind_ok"] = meta["unwind"]["exit_code"] == 0
    fatal = any("fatal" in e for e in meta["session"]["errors"])
    meta["status"] = "failed" if fatal else "ok"
    meta["finished"] = now_iso()
    write_json(out / ("meta.failed.json" if fatal else "meta.json"), meta)
    return {"status": "FAILED" if fatal else "ok",
            "seconds": meta["session"]["session_seconds"],
            "n": meta["session"].get("procedures_non_external"),
            "errors": len(meta["session"]["errors"])}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    rels = read_binlist(a.list)
    out_root = Path(a.out)
    failed = 0
    for i, rel in enumerate(rels, 1):
        res = analyse(rel, out_root, a.force)
        failed += res["status"] == "FAILED"
        print(f"[{out_root.name} {i:02d}/{len(rels)}] {rel.split('/stripped')[0]}: {res['status']} "
              f"{res.get('seconds', '')}s functions={res.get('n', '')} errors={res.get('errors', '')}", flush=True)
    print(f"{out_root.name}: done, {failed} failed of {len(rels)}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
