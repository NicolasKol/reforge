"""One append-only record shape for marks, observations, claims and checks.

Every line of records.jsonl is one JSON object:

  rec        "mark" | "observation" | "claim" | "check"
  run_id     the run this record belongs to (field: a game session; lab: one scenario run)
  seq        position in this file, 0-based, gap-free
  t_ns       monotonic nanoseconds since the run's origin (process start in the lab)
  t_wall     UTC wall clock, ISO 8601 with milliseconds
  binary_sha256  executable the record is about (as in the pilot's claim format)
  kind       what sort of mark / observation / claim / check (open vocabulary, see report)
  address    an RVA (int) when the locator is inside the executable image, else null
  locator    analyst-side name of the place: {"space": ..., ...} (see report); never a symbol
  value      the observed or claimed value (JSON)
  route      producer: "runner", "watcher:v1", "savediff:v1", "infer:v1", "grade:v1", ...
  window     [t_from_ns, t_to_ns] the record covers, or null for instants
  evidence   list of seq numbers (same file) or {"file":..., "seq":...} the record rests on
  attrs      anything else; game-specific detail lives here

Labels on claims are computed by code from evidence (see infer.py); checks are written by
grading code on the truth side only.
"""
from __future__ import annotations

import datetime as _dt
import json
import threading
import time
from pathlib import Path

FIELDS = ("rec", "run_id", "seq", "t_ns", "t_wall", "binary_sha256", "kind", "address",
          "locator", "value", "route", "window", "evidence", "attrs")


class RecordLog:
    def __init__(self, path: Path, run_id: str, binary_sha256: str, t0_ns: int):
        self.path = Path(path)
        self.run_id, self.sha, self.t0 = run_id, binary_sha256, t0_ns
        self.lock = threading.Lock()
        self.seq = sum(1 for _ in open(self.path)) if self.path.exists() else 0
        self.f = open(self.path, "a", encoding="utf-8")

    def write(self, rec: str, kind: str, *, t_ns: int | None = None, address=None, locator=None,
              value=None, route="runner", window=None, evidence=None, attrs=None) -> int:
        with self.lock:
            if t_ns is None:
                t_ns = time.perf_counter_ns() - self.t0
            obj = {"rec": rec, "run_id": self.run_id, "seq": self.seq, "t_ns": int(t_ns),
                   "t_wall": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds"),
                   "binary_sha256": self.sha, "kind": kind, "address": address, "locator": locator,
                   "value": value, "route": route, "window": window, "evidence": evidence or [],
                   "attrs": attrs or {}}
            self.f.write(json.dumps(obj, separators=(",", ":")) + "\n")
            self.f.flush()
            self.seq += 1
            return obj["seq"]

    def close(self):
        self.f.close()


def read(path: Path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)
