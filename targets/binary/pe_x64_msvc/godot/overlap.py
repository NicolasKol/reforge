"""
overlap.py - truth stages of one build while the next build compiles (coordinator, 2026-12-02 ~02:05):
"the 4.7.2 P_editor truth may run during the 4.7.1 compile ... it starts only through its normal gate (16 GB free);
never during an LTCG link of either build; if the compile's memory guard pauses cl.exe for more than about 30
minutes in total because of the oracle, note it".

Mutual exclusion of truth stages and links, by two kinds of marker file:
  <lab>/truth/<rel>/<cfgdir>/link_hold.json   written by link_gate.py when a build's first link arrives; it stays
                                              until the driver clears it after that build has finished (Godot
                                              links the console wrapper right after the main program, so a marker
                                              removed between the two links would let a stage slip in);
  <lab>/truth/truth_stage_running.json        written by the driver around each truth stage (with its pid).
The link side writes its hold first and then waits for the running marker to go; the truth side writes its marker
and then re-checks for a hold, backing off if one appeared.  So a link never runs during a stage, a stage never
starts while a link is pending, and when both arrive at once the link wins.
A marker whose pid is no longer alive is ignored (a killed driver cannot block a link).

Also: Docker Desktop / WSL handling before a link (coordinator: "Before each LTCG link you may stop Docker Desktop
and run wsl --shutdown to free vmmem, if nothing of ours is running in it. Check docker ps first, and restart
Docker afterwards").  Only stopped when no container runs and docker-desktop is the only running WSL distribution.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
from pathlib import Path

NOWIN = 0x08000000
RUNNING_NAME = "truth_stage_running.json"
HOLD_NAME = "link_hold.json"
VERSION = "overlap.1"

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        return bool(ok) and code.value == 259         # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _read(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(p: Path, obj):
    tmp = p.with_suffix(".tmp%d" % os.getpid())
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    os.replace(tmp, p)


# ---------------------------------------------------------------- link side
def set_link_hold(work_dir, why="link arrived"):
    p = Path(work_dir) / HOLD_NAME
    if not p.is_file():
        _write(p, {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(), "why": why, "version": VERSION})
    return p


def link_holds(lab: Path):
    """Hold markers of builds still in progress (any marker is honoured: the builder process ends before the driver
    clears it, so a pid check would release the hold between the two links)."""
    return sorted((lab / "truth").glob("*/*/" + HOLD_NAME))


def clear_link_holds(lab: Path, rel=None):
    out = []
    for p in link_holds(lab):
        if rel is None or p.parent.parent.name == rel:
            p.unlink(missing_ok=True)
            out.append(str(p))
    return out


def truth_running(lab: Path):
    p = lab / "truth" / RUNNING_NAME
    r = _read(p) if p.is_file() else None
    if r and pid_alive(r.get("pid")):
        return r
    return None


def wait_truth_idle(lab: Path, max_wait_s, poll_s=20, log=print):
    """Link side: wait until no truth stage runs.  Returns seconds waited and the stage waited for (or None)."""
    t0, first = time.time(), None
    while True:
        r = truth_running(lab)
        if not r:
            return round(time.time() - t0), first
        first = first or r
        if time.time() - t0 > max_wait_s:
            return round(time.time() - t0), dict(first, timed_out=True)
        log("waiting for truth stage %s to finish before the link" % r.get("stage"))
        time.sleep(poll_s)


# ---------------------------------------------------------------- truth side
class StageSlot:
    """Truth side: `with StageSlot(lab, tag) as s:` - acquire() returns False while a link hold exists."""

    def __init__(self, lab: Path, tag: str):
        self.p, self.lab, self.tag = lab / "truth" / RUNNING_NAME, lab, tag

    def try_acquire(self) -> bool:
        if link_holds(self.lab):
            return False
        _write(self.p, {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(), "stage": self.tag, "version": VERSION})
        if link_holds(self.lab):                       # a link arrived between the check and the write: it wins
            self.release()
            return False
        return True

    def release(self):
        r = _read(self.p) if self.p.is_file() else None
        if r and r.get("pid") == os.getpid():
            self.p.unlink(missing_ok=True)


# ---------------------------------------------------------------- Docker / WSL
def _run(cmd, timeout=300):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NOWIN)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, b"", repr(e).encode()


def wsl_running():
    rc, out, _ = _run(["wsl.exe", "-l", "--running", "--quiet"], 60)
    if rc is None:
        return None
    txt = out.decode("utf-16le", "replace") if b"\x00" in out else out.decode("utf-8", "replace")
    return [x.strip().strip("\x00") for x in txt.splitlines() if x.strip().strip("\x00")]


def docker_state():
    rc, out, err = _run(["docker", "desktop", "status"], 60)
    status = None
    for ln in out.decode("utf-8", "replace").splitlines():
        if ln.lower().startswith("status"):
            status = ln.split()[-1]
    rc2, out2, _ = _run(["docker", "ps", "--format", "{{.Names}} {{.Image}}"], 60)
    containers = [x for x in out2.decode("utf-8", "replace").splitlines() if x.strip()] if rc2 == 0 else None
    return {"desktop_status": status, "containers": containers, "wsl_running": wsl_running()}


def docker_free(log):
    """Stop Docker Desktop and shut WSL down if nothing runs in them.  Returns (stopped, state)."""
    st = docker_state()
    if st["desktop_status"] != "running":
        return False, dict(st, why="Docker Desktop not running")
    if st["containers"] is None:
        return False, dict(st, why="docker ps failed: not stopped (conservative)")
    if st["containers"]:
        return False, dict(st, why="containers running: not stopped")
    other = [d for d in (st["wsl_running"] or []) if not d.lower().startswith("docker-desktop")]
    if other:
        return False, dict(st, why="other WSL distributions running: not stopped")
    rc, _, err = _run(["docker", "desktop", "stop", "--timeout", "180"], 240)
    rc2, _, err2 = _run(["wsl.exe", "--shutdown"], 120)
    log("docker_stopped", state=st, stop_rc=rc, wsl_shutdown_rc=rc2,
        err=(err + err2).decode("utf-8", "replace")[-300:])
    return rc == 0, st


def docker_restart(log):
    rc, _, err = _run(["docker", "desktop", "start", "--detach"], 240)
    log("docker_restarted", rc=rc, err=err.decode("utf-8", "replace")[-300:])
    return rc == 0


# ---------------------------------------------------------------- truth-stage memory margin and hold
MARGIN_NAME = "stage_margin.json"
TRUTH_HOLD_NAME = "truth_hold.json"


def stage_phys_margin(lab: Path, default_mb: int) -> int:
    """Physical margin above a stage's measured peak (coordinator 2026-12-02 ~08:10: 3,000 MB instead of the 6,000 MB
    guard, from <lab>/truth/stage_margin.json; the commit gate is unchanged).  Default when the file is absent."""
    r = _read(Path(lab) / "truth" / MARGIN_NAME)
    try:
        return int(r["phys_margin_mb"]) if r else default_mb
    except (KeyError, TypeError, ValueError):
        return default_mb


def truth_hold(lab: Path):
    """<lab>/truth/truth_hold.json: no truth stage starts while it exists (written by stage_watch.py after it stopped
    a stage for hard paging; removed by the operator on the coordinator's word)."""
    p = Path(lab) / "truth" / TRUTH_HOLD_NAME
    return _read(p) if p.is_file() else None
