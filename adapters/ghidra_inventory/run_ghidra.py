"""Stock-Ghidra arm: run the pipeline's headless export on a list of binaries.

For every binary this does what the pipeline's analyzer does
(workers/analyzer_ghidra_decompile/runner.py::_invoke_ghidra_headless, then
run_ghidra_decompile on the raw export):

    analyzeHeadless /ghidra/projects <proj> -import <binary>
        -scriptPath /files/ghidra/scripts[;/tooleval/ghidra_scripts]
        -postScript ExportDecompJsonl.java <raw.jsonl>
        [-postScript ExportBodyRanges.java <body_ranges.jsonl>]
        -deleteProject

and writes, per binary, under <out>/<program>/<level>/:

    raw.jsonl                    Ghidra's raw export (pipeline script)
    body_ranges.jsonl            every body range (extra script, read-only)
    ghidra_decompile/            the pipeline's five files
    meta.json                    hashes, versions, timings

No analysis flag is added that the pipeline does not use.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from adapters.ghidra_inventory.common import LAB_ROOT, now_iso, read_binlist, sha256_file, split_rel, write_json  # noqa: E402

from analyzer_ghidra_decompile.runner import run_ghidra_decompile  # noqa: E402

PIPELINE_SCRIPTS = "/files/ghidra/scripts"
EXTRA_SCRIPTS = "/reforge/adapters/ghidra_inventory/ghidra_scripts"
ANALYSIS_TIMEOUT = 600  # Profile.analysis_timeout


def analyse(rel: str, out_root: Path, with_ranges: bool, force: bool, set_options: list[str]) -> dict:
    program, level = split_rel(rel)
    binary = LAB_ROOT / rel
    out = out_root / program / level
    meta_path = out / "meta.json"
    if meta_path.exists() and not force:
        return {"rel": rel, "status": "cached"}
    out.mkdir(parents=True, exist_ok=True)
    raw = out / "raw.jsonl"
    ranges = out / "body_ranges.jsonl"
    for p in (raw, ranges):
        if p.exists():
            p.unlink()

    script_path = PIPELINE_SCRIPTS + (";" + EXTRA_SCRIPTS if (with_ranges or set_options) else "")
    cmd = [
        "/ghidra/support/analyzeHeadless", "/ghidra/projects", f"tooleval_{uuid.uuid4().hex[:8]}",
        "-import", str(binary),
        "-scriptPath", script_path,
    ]
    if set_options:
        # Not what the pipeline does: analysis options changed before analysis (a named variant arm).
        cmd += ["-preScript", "ProbeAnalysisOptions.java", "", *set_options]
    cmd += [
        "-postScript", "ExportDecompJsonl.java", str(raw),
    ]
    if with_ranges:
        cmd += ["-postScript", "ExportBodyRanges.java", str(ranges)]
    cmd += ["-deleteProject"]

    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=ANALYSIS_TIMEOUT)
        exit_code, tail = r.returncode, (r.stdout + "\n" + r.stderr)[-4000:]
    except subprocess.TimeoutExpired:
        exit_code, tail = -1, "timeout"
    seconds = round(time.time() - t0, 1)

    ok = exit_code == 0 and raw.exists() and raw.stat().st_size > 0
    meta = {
        "arm": out_root.name,
        "binary_rel": rel,
        "binary_path": str(binary),
        "binary_sha256": sha256_file(binary),
        "ghidra_version_env": os.environ.get("GHIDRA_VERSION"),
        "command": cmd,
        "exit_code": exit_code,
        "analyze_headless_seconds": seconds,
        "export_script_sha256": sha256_file(Path(PIPELINE_SCRIPTS) / "ExportDecompJsonl.java"),
        "with_body_ranges": with_ranges,
        "analysis_options_changed": set_options,
        "finished": now_iso(),
    }
    if not ok:
        meta["status"] = "failed"
        meta["output_tail"] = tail
        write_json(out / "meta.failed.json", meta)
        return {"rel": rel, "status": "FAILED", "seconds": seconds}

    report, functions, _v, _c, _calls = run_ghidra_decompile(
        binary_path=str(binary),
        output_dir=out / "ghidra_decompile",
        raw_jsonl_path=str(raw),
    )
    meta.update({
        "status": "ok",
        "ghidra_version": report.ghidra_version,
        "java_version": report.java_version,
        "binary_verdict": report.binary_verdict,
        "n_functions": len(functions),
    })
    write_json(meta_path, meta)
    return {"rel": rel, "status": "ok", "seconds": seconds, "n": len(functions)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-ranges", action="store_true",
                    help="run the pipeline script alone, exactly as the pipeline does")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--set-option", action="append", default=[], metavar="NAME=VALUE",
                    help="change a Ghidra analysis option before analysis (variant arm; not the pipeline's invocation)")
    a = ap.parse_args()

    rels = read_binlist(a.list)
    out_root = Path(a.out)
    failed = 0
    for i, rel in enumerate(rels, 1):
        res = analyse(rel, out_root, not a.no_ranges, a.force, a.set_option)
        failed += res["status"] == "FAILED"
        print(f"[{out_root.name} {i:02d}/{len(rels)}] {rel.split('/stripped')[0]}: "
              f"{res['status']} {res.get('seconds', '')} {res.get('n', '')}", flush=True)
    print(f"{out_root.name}: done, {failed} failed of {len(rels)}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
