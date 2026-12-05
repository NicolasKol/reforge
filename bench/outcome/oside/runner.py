"""Scenario runner: a scripted player with marks.

A scenario is {"name", "seed", "map": [x, y], "watch": {...}, "steps": [...]}. Steps:

  {"do": "advance", "days": n}            lockstep: unpause, run n game days, pause (game script)
  {"do": "unpause"} / {"do": "pause"}     via the game script
  {"do": "sleep", "s": x}                 wall-clock wait (live mode)
  {"do": "gs", "op": ..., ...}            any game-script action (sign, found_town, ...)
  {"do": "rcon", "cmd": "..."}            any console command (setting changes go here)
  {"do": "save", "name": "..."}           console `save`, file copied into the run folder
  {"do": "snapshot", "label": "..."}      full memory snapshot by the watcher
  {"do": "mark", "label": "..."}          a bare mark, like the field's marker key

Every step writes a `step_begin` mark just before it is sent and a `step_end` mark when the
game acknowledged it, with game tick, date and command-log frames; snapshots around steps
are taken when the step says "snap": true (lockstep runs, game paused).
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import admin as A
from .records import RecordLog
from .server import Server
from .watcher import Watcher


class Runner:
    def __init__(self, scenario: dict, run_dir: Path, template: Path, binary_sha256: str,
                 interval_ms: float | None = None):
        self.sc = scenario
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "scenario.json").write_text(json.dumps(scenario, indent=1))
        self.template = Path(template)
        self.sha = binary_sha256
        w = scenario.get("watch", {})
        self.interval_ms = interval_ms if interval_ms is not None else w.get("interval_ms", 100)
        self.watch_classes = w.get("classes", ["image", "heap", "stack", "mapped"])
        self.msg_id = 100
        self.cmd_names = {}

    # ---- helpers
    def _gs(self, op: dict, timeout: float = 120.0):
        self.msg_id += 1
        mid = self.msg_id
        op = dict(op, id=mid)
        t0 = self.now()
        self.admin.gamescript(op)
        t, kind, f = self.admin.wait_for(lambda k, f: k == "GAMESCRIPT" and f.get("json", {}).get("ack") == mid, timeout)
        return t0, t - self.t0, f["json"]

    def now(self):
        return time.perf_counter_ns() - self.t0

    def _on_packet(self, t, kind, f):
        if kind == "CONSOLE":
            self.log.write("observation", "console", t_ns=t - self.t0, route="admin_port",
                           value=f.get("text"), attrs={"origin": f.get("origin")})
        elif kind == "CMD_LOGGING":
            d = bytes.fromhex(f.get("data_hex", ""))
            # data: uint16 length + command payload, then uint32 frame (checked on the lab build)
            ln = int.from_bytes(d[:2], "little") if len(d) >= 2 else 0
            payload, frame = d[2:2 + ln], int.from_bytes(d[2 + ln:6 + ln], "little") if len(d) >= 6 + ln else None
            self.cmd_log.append((t - self.t0, f["cmd"], frame))
            self.log.write("observation", "game_command", t_ns=t - self.t0, route="admin_port",
                           value=self.cmd_names.get(f["cmd"], f["cmd"]),
                           attrs={"cmd": f["cmd"], "company": f["company"], "client": f["client"],
                                  "frame": frame, "payload_hex": payload.hex()})
        elif kind == "CMD_NAMES":
            for cid, name in f.get("names", []):
                self.cmd_names[cid] = name

    # ---- run
    def run(self):
        sc = self.sc
        self.server = Server(self.run_dir, self.template, seed=sc["seed"], map_x=sc.get("map", [8, 8])[0],
                             map_y=sc.get("map", [8, 8])[1], extra_cfg=sc.get("extra_cfg", ""))
        self.admin = self.server.start()
        self.t0 = self.server.t_start_ns
        self.log = RecordLog(self.run_dir / "records.jsonl", sc["name"] + "@" + self.run_dir.name, self.sha, self.t0)
        self.cmd_log = []
        self.watcher = None
        try:
            self.admin.listeners.append(self._on_packet)
            self.admin.update(A.UPD_CONSOLE, A.FREQ_AUTOMATIC)
            self.admin.update(A.UPD_GAMESCRIPT, A.FREQ_AUTOMATIC)
            self.admin.update(A.UPD_CMD_LOGGING, A.FREQ_AUTOMATIC)
            self.admin.poll(A.UPD_CMD_NAMES)
            self.log.write("mark", "process_start", t_ns=0, attrs={"pid": self.server.proc.pid, "seed": sc["seed"],
                                                                   "admin_port": self.server.admin_port})
            # the game script pauses the game on its first tick; ask it whether it is there
            for _ in range(120):
                try:
                    _, te, res = self._gs({"op": "hello"}, timeout=1.0)
                    break
                except TimeoutError:
                    continue
            else:
                raise TimeoutError("game script did not answer")
            self.log.write("mark", "script_ready", t_ns=te, value=res)
            if self.interval_ms is not None and self.interval_ms >= 0:
                self.watcher = Watcher(self.server.proc.pid, self.run_dir / "watch", self.t0,
                                       interval_ms=self.interval_ms, classes=self.watch_classes)
                self.watcher.start()
                self.log.write("mark", "watcher_start", attrs={"interval_ms": self.interval_ms,
                                                               "classes": self.watch_classes})
            for i, step in enumerate(sc["steps"]):
                self._step(i, step)
        finally:
            wstats = self.watcher.stop() if self.watcher else None
            code = self.server.stop()
            self.log.write("mark", "process_exit", value=code, attrs={"watcher": wstats})
            self.log.close()
            shutil.rmtree(self.run_dir / "game", ignore_errors=True)
        return {"run_dir": str(self.run_dir), "exit": code, "watcher": wstats}

    def _poke(self, rva: int, data: bytes):
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x0008 | 0x0020 | 0x0010 | 0x0400, False, self.server.proc.pid)  # VM_OPERATION|VM_WRITE|VM_READ|QUERY
        base = None
        for r in self.watcher.pm.regions():
            if r.module == "target.exe":
                base = r.module_base
                break
        addr = base + rva
        old = ctypes.create_string_buffer(len(data))
        n = ctypes.c_size_t()
        k.ReadProcessMemory(ctypes.c_void_p(h), ctypes.c_void_p(addr), old, len(data), ctypes.byref(n))
        ok = k.WriteProcessMemory(ctypes.c_void_p(h), ctypes.c_void_p(addr), data, len(data), ctypes.byref(n))
        k.CloseHandle(ctypes.c_void_p(h))
        t = self.now()
        self.log.write("mark", "intervention", t_ns=t, address=rva,
                       locator={"space": "image", "module": "target.exe", "rva": rva},
                       value={"old": old.raw.hex(), "new": data.hex(), "ok": bool(ok)}, route="runner:poke")
        return t, {"old": old.raw.hex(), "new": data.hex(), "ok": bool(ok)}

    def _snap(self, label):
        if self.watcher:
            ta, tb = self.watcher.snapshot(label)
            self.log.write("mark", "snapshot", t_ns=tb, value=label, window=[ta, tb], route="watcher:v1")

    def _step(self, i: int, st: dict):
        do = st["do"]
        label = st.get("label", f"{i}:{do}")
        if st.get("snap"):
            self._snap(f"{i:03d}_pre")
        n_cmd = len(self.cmd_log)
        tb = self.now()
        sb = self.log.write("mark", "step_begin", t_ns=tb, value=label, attrs={"step": i, "spec": st})
        res, te = {}, None
        if do == "advance":
            _, te, res = self._gs({"op": "advance", **{k: st[k] for k in ("days", "ticks") if k in st}},
                                  timeout=st.get("timeout", 600))
        elif do in ("pause", "unpause"):
            _, te, res = self._gs({"op": do})
        elif do == "gs":
            _, te, res = self._gs({k: v for k, v in st.items() if k not in ("do", "label", "snap", "expect_cmd", "kind", "rep")})
        elif do == "rcon":
            _, t_end, lines = self.admin.rcon_collect(st["cmd"], st.get("timeout", 30))
            te, res = t_end - self.t0, {"lines": lines}
        elif do == "save":
            name = st.get("name", f"s{i:03d}")
            _, t_end, lines = self.admin.rcon_collect(f"save {name}", 60)
            te, res = t_end - self.t0, {"lines": lines}
            src = self.server.game / "save" / f"{name}.sav"
            dst = self.run_dir / "saves" / f"{name}.sav"
            dst.parent.mkdir(exist_ok=True)
            if src.exists():
                shutil.copy2(src, dst)
                res["file"] = str(dst)
        elif do == "sleep":
            time.sleep(st["s"])
            te = self.now()
        elif do == "snapshot":
            self._snap(st["label"])
            te = self.now()
        elif do == "mark":
            te = tb
        elif do == "poke":
            # the one designed intervention: write bytes into the target's image data, logged
            te, res = self._poke(st["rva"], bytes(st["bytes"]))
        else:
            raise ValueError(f"unknown step {do}")
        # an action that issues a game command is complete when the command log shows it
        if st.get("expect_cmd"):
            end = time.monotonic() + 10
            while len(self.cmd_log) == n_cmd and time.monotonic() < end:
                time.sleep(0.005)
            if len(self.cmd_log) > n_cmd:
                te = max(te, self.cmd_log[-1][0])
        self.log.write("mark", "step_end", t_ns=te, value=label, evidence=[sb],
                       attrs={"step": i, "do": do, "result": res,
                              "commands": [{"t_ns": c[0], "cmd": self.cmd_names.get(c[1], c[1]), "frame": c[2]}
                                           for c in self.cmd_log[n_cmd:]]})
        if st.get("snap"):
            self._snap(f"{i:03d}_post")
