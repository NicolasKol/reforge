"""Block until free >= a GB and commit headroom >= b GB (polls every 30 s)."""
import sys, time
from bench.harness.difftools.run import free_gb, commit_headroom_gb
a, b = float(sys.argv[1]), float(sys.argv[2])
while free_gb() < a or commit_headroom_gb() < b:
    time.sleep(30)
