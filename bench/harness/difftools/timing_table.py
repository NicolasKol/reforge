"""Per-step wall time and peak memory of the diff tools, from the stored run records only (no reruns, no grader).

Coordinator request 2026-12-03 ~07:30 UTC, for an after-the-fact speed comparison with the lab matcher.
Sources:
- OpenTTD (local tower): lab-corpus/diff_tools/out/{builds,pairs}/*/{meta.json,host_mem.json}.
Fields:
- meta.json (measure.py, inside the container, one measured call): wall_s, rss_peak_mb (sum of VmRSS, sampled
  1/s), cgroup_peak_mb (memory.peak at the end of that call, page cache included).
- host_mem.json (run.py, on the host, whole container): host_wall_s, cap_gb, heap, killed_for_memory, returncode.
For an analysis, the measured call is call 1 (import + auto-analysis + BinExport export); call 2 (gzf + function
list) is not measured on its own, so "call 2" = host_wall_s - wall_s, which also holds container start and copying.
Usage: python timing_table.py  (prints Markdown)
"""
import json
import re
from pathlib import Path

from targets.lab import lab_root
OUT = lab_root() / "diff_tools" / "out"

PAIRS = [  # (pair id, section, note)
    ("15.3P-rebuild", "§12.1", "same addresses, control"),
    ("rebuild-renamed", "§12.1", ""),
    ("15.2P-15.3P", "§12.1", "matcher tuning pair"),
    ("15.2nl-15.3nl", "§12.1", "held out"),
    ("15.3P-noltcg", "§12.1", ""),
    ("15.3P-Piltcg", "§12.1", ""),
    ("15.3P-Od", "§12.1", ""),
    ("15.3P-16.0RC1na", "§12.1/§12.4", ""),
    ("15.3P-16.0RC1", "§12.1", "superseded for the tools by 16.0RC1na"),
    ("15.3Pi-16.0RC1Pina", "§13/§15", "game-like"),
    ("15.3Pinogs-16.0RC1Pinogs", "§14/§15", "game-like /GS-"),
]
TOOLS = ["bindiff", "bindiff-noaddrnames", "vt-default", "vt-heap8g", "ghidriff"]


def load(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def heap(hm, meta):
    if hm and hm.get("ghidra_heap_gb_effective"):
        return f"{hm['ghidra_heap_gb_effective']:g}"
    return "2*"  # analyzeHeadless default; the MAXMEM env these runs set is not honoured (§15)


def grep_any(d, pat, names=("docker.stdout", "ghidra.log", "script.log", "ghidriff.log")):
    for n in names:
        f = Path(d) / n
        if f.exists() and re.search(pat, f.read_text(errors="replace")):
            return True
    return False


def outcome(d, hm, meta, product_ok):
    if hm is None:
        return "no host record"
    k = hm.get("killed_for_memory") or ""
    rc = hm.get("returncode")
    if k.startswith("time limit"):
        return "timeout (guard)"
    if k:
        return "stopped by host-memory guard"
    if rc == 0 and product_ok:
        return "finished"
    if d is not None and grep_any(d, r"OutOfMemoryError"):
        return f"OOM (Java heap), rc {rc}"
    if rc in (137, 247, -9):
        return f"OOM (killed at the cap), rc {rc}"
    return f"failed, rc {rc}"


def fmt_s(x):
    if x is None:
        return "not recorded"
    x = float(x)
    return f"{x:,.0f} s" if x < 3600 else f"{x:,.0f} s ({x / 3600:.1f} h)"


def fmt_mb(x):
    return "not recorded" if x is None else f"{x / 1024:.1f} GiB"


def build_rows(builds_dir, names, host, use_count):
    rows = []
    for b in names:
        d = builds_dir / b
        meta, hm, summ = load(d / "meta.json"), load(d / "host_mem.json"), load(d / "summary.json")
        ok = (d / "functions_final.jsonl").exists()
        hw, w = (hm or {}).get("host_wall_s"), (meta or {}).get("wall_s")
        c2 = f"{hw - w:,.0f} s" if hw is not None and w is not None else "not recorded"
        be = f"{summ['binexport_ms'] / 1000:,.0f} s" if summ and summ.get("binexport_ms") else "not recorded"
        rows.append((b, use_count.get(b, 0), host, (hm or {}).get("cap_gb"), heap(hm, meta), fmt_s(w), be, c2,
                     fmt_s(hw), fmt_mb((meta or {}).get("cgroup_peak_mb")), fmt_mb((meta or {}).get("rss_peak_mb")),
                     outcome(d, hm, meta, ok)))
    return rows


def main():
    pair_builds, use_count = {}, {}
    for pid, _, _ in PAIRS:
        for t in TOOLS:
            m = load(OUT / "pairs" / pid / t / "meta.json")
            if m and m.get("old"):
                pair_builds[pid] = (m["old"], m["new"])
                break
        for b in pair_builds.get(pid, ()):
            use_count[b] = use_count.get(b, 0) + 1
    print("#### OpenTTD analyses, one per build (tower, Ryzen 7 7800X3D, Docker Desktop/WSL2; 4 CPUs per container)\n")
    print("| build | used by N of the 11 pairs | host | cap GB | Ghidra heap GB | call 1: analysis + BinExport | of which BinExport export | call 2: gzf + list (host − call 1) | whole step (host wall) | peak, cgroup (call 1) | peak, RSS (call 1) | outcome |")
    print("|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    builds = sorted({b for v in pair_builds.values() for b in v})
    for r in build_rows(OUT / "builds", builds, "tower", use_count):
        print("| " + " | ".join("–" if v is None else str(v) for v in r) + " |")
    for b in ("15.2_noltcg_stopped1", "15.2_noltcg_stopped2"):
        hm = load(OUT / "builds" / b / "host_mem.json")
        print(f"| {b} (stopped attempt, not counted) | – | tower | {hm.get('cap_gb')} | 2* | not recorded | – | – | "
              f"{fmt_s(hm.get('host_wall_s'))} | not recorded | not recorded | {outcome(None, hm, None, False)} |")

    print("\n#### OpenTTD per pair (tower; 4 CPUs per container; the analyses above are not included)\n")
    print("| pair | section | tool | cap GB | Ghidra heap GB | tool wall (in container) | whole step (host wall) | peak, cgroup | peak, RSS | outcome |")
    print("|---|---|---|---:|---:|---:|---:|---:|---:|---|")
    for pid, sec, note in PAIRS:
        o, n = pair_builds[pid]
        label = f"{pid} ({o} → {n}{'; ' + note if note else ''})"
        for t in TOOLS + ["ghidriff_stopped_run1", "vt-default_interrupted"]:
            d = OUT / "pairs" / pid / t
            if not d.exists():
                continue
            meta, hm = load(d / "meta.json"), load(d / "host_mem.json")
            ok = (t.startswith("vt") and (d / "matches.jsonl").exists() and (d / "matches.jsonl").stat().st_size > 0) \
                or (t.startswith("bindiff") and any(d.glob("*.BinDiff"))) or t == "ghidriff"
            res = outcome(d, hm, meta, ok)
            if t == "vt-default_interrupted":
                res = "first run, folder kept; finished (same matches.jsonl as the graded rerun, §12.3 F16); not counted"
            if t == "ghidriff_stopped_run1":
                res += " (4 workers, first attempt; not counted)"
            hp = heap(hm, meta) if t.startswith(("vt", "ghidriff")) else "–"
            print(f"| {label} | {sec} | {t} | {(hm or {}).get('cap_gb', '–')} | {hp} | {fmt_s((meta or {}).get('wall_s'))} | "
                  f"{fmt_s((hm or {}).get('host_wall_s')) if hm else 'not recorded'} | {fmt_mb((meta or {}).get('cgroup_peak_mb'))} | "
                  f"{fmt_mb((meta or {}).get('rss_peak_mb'))} | {res} |")
            label = ""
        print(f"| | | same-address rule | – | – | not timed | not timed | not recorded | not recorded | ran (graded) |")


if __name__ == "__main__":
    main()
