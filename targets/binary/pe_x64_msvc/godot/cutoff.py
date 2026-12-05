"""
cutoff.py - tonight's cutoff for the optional steps (coordinator, 2026-12-01 ~18:40): "editor noltcg truth, Od and
Piltcg ... last and optional for tonight. If they would start after about 06:00, don't start them."

The running driver (priority_godot.py) cannot be changed while it runs, but every step it starts is a fresh
subprocess (build_godot.py, pipeline_godot.py), so the check lives there.  The cutoff is a file, so it can be
moved or removed without touching code: <lab>/truth/optional_cutoff.json
  {"not_after": "2026-12-02T06:00:00", "build_configs": ["Od", "Piltcg"], "truth_configs": ["noltcg_editor", "Od_", "Piltcg_"]}
truth_configs entries ending in "_" are prefixes.  Also: gate_waiting() writes a log event when a stage waits at its
memory gate, with the largest memory holders, so the watching session can tell the coordinator what holds it.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

NOWIN = 0x08000000


def _load(lab: Path):
    p = lab / "truth" / "optional_cutoff.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def past(lab: Path):
    c = _load(lab)
    return bool(c) and time.strftime("%Y-%m-%dT%H:%M:%S") >= c["not_after"], c


def build_refused(lab: Path, config: str):
    is_past, c = past(lab)
    return is_past and config in c.get("build_configs", []), c


def truth_refused(lab: Path, cfgdir: str):
    is_past, c = past(lab)
    if not is_past:
        return False, c
    for x in c.get("truth_configs", []):
        if (x.endswith("_") and cfgdir.startswith(x)) or cfgdir == x:
            return True, c
    return False, c


def top_memory_holders(n=8):
    ps = ("Get-Process | Sort-Object PrivateMemorySize64 -Descending | Select-Object -First %d "
          "@{n='name';e={$_.Name}},@{n='pid';e={$_.Id}},@{n='private_mb';e={[int]($_.PrivateMemorySize64/1MB)}},"
          "@{n='ws_mb';e={[int]($_.WorkingSet64/1MB)}} | ConvertTo-Json -Compress" % n)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                           timeout=60, creationflags=NOWIN)
        return json.loads(r.stdout)
    except Exception as e:  # noqa: BLE001 - diagnostics only
        return [{"error": repr(e)}]


class GateWaitLogger:
    """log callback for memwatch.wait_for_memory: prints every poll; every `every_s` seconds of waiting it appends a
    "stage_gate_waiting" event to overnight_godot.log with the memory state and the largest holders."""

    def __init__(self, logfile: Path, tag: str, every_s=600):
        self.logfile, self.tag, self.every_s, self.t0, self.last = logfile, tag, every_s, time.time(), None

    def __call__(self, s):
        print(s, flush=True)
        now = time.time()
        if now - self.t0 >= self.every_s and (self.last is None or now - self.last >= self.every_s):
            self.last = now
            rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "stage_gate_waiting", "stage": self.tag,
                   "waited_s": round(now - self.t0), "state": s[:400], "top_private_memory": top_memory_holders()}
            with open(self.logfile, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
