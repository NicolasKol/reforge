"""ghidriff 1.0.0 matching on one pair, run the way ghidriff's own CLI runs it, minus the report.

Usage (inside the container, ghidriff's venv): gd_run.py <old.gzf> <new.gzf> <out dir>

- Arguments are parsed by ghidriff's own parser with the CLI defaults plus --no-symbols.
- The engine is the CLI default (VersionTrackingDiff); --no-threaded, so max_workers=1 (agreed rerun mode; the CLI default would use
  the host CPU count).
- The programs are the shared Ghidra 12.0.3 analysis, imported from the gzf files. They are already
  analysed, so ghidriff's analyze_project skips them (see CONFIG.md, deviation 1).
- Matching = engine.find_matches(p1, p2) on read-only programs with ghidriff's decompilers set up,
  exactly as GhidraDiffEngine.diff_bins does before it builds the report.
- Observability only: the match dict is written to pre_decomp.jsonl when ghidriff enters its last
  step (decomp_correlate), and the final list to matches.jsonl.
"""
import json
import sys
import time
from pathlib import Path

from ghidriff import GhidraDiffEngine
from ghidriff.parser import get_parser
import ghidriff.version_tracking_diff as vtd


def rva(addr, base):
    return int(addr.getOffset()) - base


def main():
    old_gzf, new_gzf, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    parser = get_parser()
    GhidraDiffEngine.add_ghidra_args_to_parser(parser)
    args = parser.parse_args([str(old_gzf), str(new_gzf), "--no-symbols", "--no-threaded", "-o", str(out)])

    engine = vtd.VersionTrackingDiff(
        args=args, verbose=True, threaded=args.threaded, max_workers=1,
        max_ram_percent=args.max_ram_percent, print_jvm_flags=args.print_flags,
        jvm_args=args.jvm_args, force_analysis=args.force_analysis, force_diff=args.force_diff,
        verbose_analysis=args.va, no_symbols=args.no_symbols,
        engine_log_path=out / "ghidriff.log", engine_log_level=args.log_level,
        engine_file_log_level=args.file_log_level, min_func_len=args.min_func_len,
        use_calling_counts=args.use_calling_counts, bsim=args.bsim, bsim_full=args.bsim_full,
        gdts=args.gdt, base_address=args.base_address, program_options=args.program_options)

    project_path = Path("/tmp/gdproj")
    engine.setup_project([old_gzf, new_gzf], project_path, "ghidriff", project_path / "symbols", None)
    engine.analyze_project()

    p1_name = engine.gen_proj_bin_name_from_path(old_gzf)
    p2_name = engine.gen_proj_bin_name_from_path(new_gzf)
    p1 = engine.project.openProgram("/", p1_name, True)
    p2 = engine.project.openProgram("/", p2_name, True)
    b1, b2 = int(p1.getImageBase().getOffset()), int(p2.getImageBase().getOffset())
    fm1, fm2 = p1.getFunctionManager(), p2.getFunctionManager()
    engine.setup_decompliers(p1, p2)

    def write_dict(path, matches):
        n = 0
        with open(path, "w") as f:
            for (a1, a2), types in matches.items():
                if a1.isExternalAddress() or a2.isExternalAddress():
                    continue
                f.write(json.dumps({"old": rva(a1, b1), "new": rva(a2, b2), "types": list(types.keys())}) + "\n")
                n += 1
        return n

    orig_decomp = vtd.decomp_correlate
    marks = {}

    def snapshot_then_decomp(self, matches, p1_missing, p2_missing, p1_matches, p2_matches):
        marks["pre_decomp_n"] = write_dict(out / "pre_decomp.jsonl", matches)
        marks["pre_decomp_t"] = time.time()
        marks["unmatched_old"] = len(p1_missing)
        marks["unmatched_new"] = len(p2_missing)
        return orig_decomp(self, matches, p1_missing, p2_missing, p1_matches, p2_matches)

    vtd.decomp_correlate = snapshot_then_decomp

    t0 = time.time()
    unmatched, matched, skip_types = engine.find_matches(p1, p2)
    t1 = time.time()
    n = 0
    with open(out / "matches.jsonl", "w") as f:
        for s1, s2, types in matched:
            a1, a2 = s1.getAddress(), s2.getAddress()
            if a1.isExternalAddress() or a2.isExternalAddress():
                continue
            f.write(json.dumps({"old": rva(a1, b1), "new": rva(a2, b2), "types": list(types)}) + "\n")
            n += 1
    summary = {
        "matches_written": n, "find_matches_s": round(t1 - t0, 1),
        "functions_old": fm1.getFunctionCount(), "functions_new": fm2.getFunctionCount(),
        "decomp_step_s": round(t1 - marks["pre_decomp_t"], 1) if "pre_decomp_t" in marks else None,
        **{k: v for k, v in marks.items() if k != "pre_decomp_t"},
        "programs": [p1_name, p2_name], "ghidriff_version": engine.version,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    engine.shutdown_decompilers(p1, p2)
    print("gd_run done", summary)


if __name__ == "__main__":
    main()
