"""Run a command inside the diff-tools container and record wall time and peak memory.

Usage: python3 measure.py <meta.json> [key=value ...] -- <command ...>

Peak memory is taken two ways:
- rss_peak_mb: the largest sum of VmRSS over all processes in the container, sampled every second
  (the JVM plus decompiler or BinDiff processes);
- cgroup_peak_mb: the container cgroup's memory.peak at the end (includes page cache, so it is an
  upper bound).
"""
import json
import os
import subprocess
import sys
import threading
import time


def rss_total_kb():
    total = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        total += int(line.split()[1])
                        break
        except OSError:
            pass
    return total


def main():
    argv = sys.argv[1:]
    meta_path = argv[0]
    sep = argv.index("--")
    extra = dict(kv.split("=", 1) for kv in argv[1:sep])
    cmd = argv[sep + 1:]
    peak = [0]
    done = threading.Event()

    def sampler():
        while not done.is_set():
            peak[0] = max(peak[0], rss_total_kb())
            done.wait(1.0)

    t = threading.Thread(target=sampler, daemon=True)
    t.start()
    t0 = time.time()
    rc = subprocess.call(cmd)
    t1 = time.time()
    done.set()
    t.join()
    cg = None
    for p in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        try:
            cg = int(open(p).read().strip()) // (1024 * 1024)
            break
        except (OSError, ValueError):
            pass
    meta = {
        "cmd": cmd,
        "returncode": rc,
        "wall_s": round(t1 - t0, 1),
        "rss_peak_mb": peak[0] // 1024,
        "cgroup_peak_mb": cg,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)),
        "env_MAXMEM": os.environ.get("MAXMEM"),
        **extra,
    }
    os.makedirs(os.path.dirname(meta_path) or ".", exist_ok=True)
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=1)
    sys.exit(rc)


if __name__ == "__main__":
    main()
