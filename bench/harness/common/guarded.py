"""Run a host command under the agreed memory limits (stop below 3 GB free or 2 GB commit headroom).

    python guarded.py <command ...>
"""
import subprocess
import sys
import time

from bench.harness.difftools.run import NO_WINDOW, commit_headroom_gb, free_gb

p = subprocess.Popen(sys.argv[1:], creationflags=NO_WINDOW)
low_f, low_c = free_gb(), commit_headroom_gb()
while p.poll() is None:
    time.sleep(2)
    f, c = free_gb(), commit_headroom_gb()
    low_f, low_c = min(low_f, f), min(low_c, c)
    if f < 3.0 or c < 2.0:
        p.kill()
        print(f"[guard] killed: free {f:.2f} GB, commit headroom {c:.2f} GB", flush=True)
        sys.exit(3)
print(f"[guard] rc={p.returncode} free min {low_f:.1f} GB, commit headroom min {low_c:.1f} GB", flush=True)
sys.exit(p.returncode)
