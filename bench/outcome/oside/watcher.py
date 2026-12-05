"""Instrument 1: a sampling watcher over the target's writable memory (read-only).

Every `interval_ms` it reads every committed writable region of the classes it watches
and logs which 8-byte words changed since the previous read, with old and new values.
At marks the runner can ask for a full snapshot (all regions, compressed).

Files in out_dir:
  watch.bin       change log: per (sample, region) a record header + offsets + old + new
  samples.jsonl   one line per sample: timing, bytes read, words changed, failures
  regions.jsonl   region map whenever it changes (classes from the OS, see procmem.py)
  snap_<label>.npz full snapshots taken at marks
"""
from __future__ import annotations

import json
import struct
import threading
import time
from pathlib import Path

import numpy as np

from .procmem import ProcMem, Region

def _write_snapshot(path, meta_bytes, arrays):
    """Runs in a separate process: compression must not stall the sampler thread (GIL)."""
    np.savez_compressed(path, meta=np.frombuffer(meta_bytes, dtype=np.uint8), **arrays)
    return str(path)


REC = struct.Struct("<IQIQI")       # magic, t_ns, sample, region_base, n
MAGIC = 0x57415443                  # 'WATC'


class Watcher:
    def __init__(self, pid: int, out_dir: Path, t0_ns: int, interval_ms: float = 100.0,
                 classes=("image", "heap", "stack", "mapped"), refresh_every: int = 20,
                 exe_module: str = "target.exe"):
        self.pm = ProcMem(pid)
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.t0 = t0_ns
        self.interval = interval_ms / 1000.0
        self.classes = set(classes)
        self.refresh_every = refresh_every
        self.exe_module = exe_module.lower()
        self.lock = threading.Lock()
        self.prev: dict[int, np.ndarray] = {}
        self.regions: list[Region] = []
        self.sample_no = 0
        self.stop_ev = threading.Event()
        self.thread = None
        self.f_bin = open(self.out / "watch.bin", "ab")
        self.f_samples = open(self.out / "samples.jsonl", "a")
        self.f_regions = open(self.out / "regions.jsonl", "a")
        self.stats = {"samples": 0, "bytes_read": 0, "words_changed": 0, "late": 0}
        self.pool, self.pending = None, []
        self._refresh(force=True)

    def now(self):
        return time.perf_counter_ns() - self.t0

    def _watched(self, r: Region):
        return r.cls in self.classes

    def _refresh(self, force=False):
        regs = [r for r in self.pm.regions() if self._watched(r)]
        sig = [(r.base, r.size, r.cls) for r in regs]
        if force or sig != [(r.base, r.size, r.cls) for r in self.regions]:
            self.regions = regs
            self.f_regions.write(json.dumps({"t_ns": self.now(), "sample": self.sample_no,
                                             "regions": [r.to_json() for r in regs]}) + "\n")
            self.f_regions.flush()
            keep = {r.base for r in regs}
            for b in list(self.prev):
                if b not in keep:
                    del self.prev[b]

    def _read_all(self):
        cur = {}
        for r in self.regions:
            a = np.empty(r.size // 8, dtype=np.uint64)
            if self.pm.read_into(r.base, a):
                cur[r.base] = a
        return cur

    def sample(self):
        """One sample: read everything watched, log changed words against the previous read."""
        with self.lock:
            if self.sample_no % self.refresh_every == 0:
                self._refresh()
            t_a = self.now()
            cur = self._read_all()
            t_b = self.now()
            n_changed = 0
            nbytes = 0
            for base, a in cur.items():
                nbytes += a.nbytes
                p = self.prev.get(base)
                if p is not None and p.shape == a.shape:
                    idx = np.flatnonzero(p != a)
                    if idx.size:
                        n_changed += idx.size
                        self.f_bin.write(REC.pack(MAGIC, t_b, self.sample_no, base, idx.size))
                        self.f_bin.write((idx * 8).astype(np.uint32).tobytes())
                        self.f_bin.write(p[idx].tobytes())
                        self.f_bin.write(a[idx].tobytes())
                self.prev[base] = a
            self.f_samples.write(json.dumps({"sample": self.sample_no, "t_start_ns": t_a, "t_end_ns": t_b,
                                             "regions": len(cur), "bytes": nbytes, "words_changed": int(n_changed),
                                             "read_failures": self.pm.read_failures}) + "\n")
            self.sample_no += 1
            self.stats["samples"] += 1
            self.stats["bytes_read"] += nbytes
            self.stats["words_changed"] += int(n_changed)
            return t_a, t_b, n_changed

    def snapshot(self, label: str):
        """Full copy of all watched regions (taken under the same lock as samples)."""
        with self.lock:
            self._refresh()
            t_a = self.now()
            cur = self._read_all()
            t_b = self.now()
            meta = {"label": label, "t_start_ns": t_a, "t_end_ns": t_b,
                    "regions": [r.to_json() for r in self.regions if r.base in cur]}
        # compression runs in a worker process, so sampling is held up only for the read itself
        arrays = {f"r{b:x}": a for b, a in cur.items()}
        if self.pool is None:
            from concurrent.futures import ProcessPoolExecutor
            self.pool = ProcessPoolExecutor(max_workers=1)
        self.pending.append(self.pool.submit(_write_snapshot, self.out / f"snap_{label}.npz",
                                             json.dumps(meta).encode(), arrays))
        return t_a, t_b

    def _loop(self):
        nxt = time.perf_counter()
        while not self.stop_ev.is_set():
            try:
                self.sample()
            except Exception as e:  # process gone or similar: record and stop
                self.f_samples.write(json.dumps({"sample": self.sample_no, "error": repr(e)}) + "\n")
                break
            nxt += self.interval
            delay = nxt - time.perf_counter()
            if delay < 0:
                self.stats["late"] += 1
                nxt = time.perf_counter()
            else:
                self.stop_ev.wait(delay)

    def start(self):
        if self.interval > 0:
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_ev.set()
        if self.thread:
            self.thread.join(10)
        for f in self.pending:
            f.result()
        if self.pool:
            self.pool.shutdown()
        for f in (self.f_bin, self.f_samples, self.f_regions):
            f.flush()
            f.close()
        self.pm.close()
        return self.stats


def read_changes(path: Path):
    """Yield (t_ns, sample, region_base, offsets, old, new) from a watch.bin file."""
    data = Path(path).read_bytes()
    i = 0
    while i < len(data):
        magic, t, s, base, n = REC.unpack_from(data, i)
        if magic != MAGIC:
            raise ValueError(f"bad record at {i}")
        i += REC.size
        off = np.frombuffer(data, np.uint32, n, i); i += 4 * n
        old = np.frombuffer(data, np.uint64, n, i); i += 8 * n
        new = np.frombuffer(data, np.uint64, n, i); i += 8 * n
        yield t, s, base, off, old, new


def load_snapshot(path: Path):
    z = np.load(path)
    meta = json.loads(bytes(z["meta"]).decode())
    arrays = {int(k[1:], 16): z[k] for k in z.files if k.startswith("r")}
    return meta, arrays
