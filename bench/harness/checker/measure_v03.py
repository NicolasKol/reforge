"""Launcher for checker_v03 with load-independent measurements (the checker itself is unchanged).

python measure_v03.py <spec.json> <out.json>        (same CLI as checker_v03.py; use run.py --checker measure_v03.py)

Adds to the record, by wrapping (observation only):
  cpu_s           CPU time of the checker process (user + system), from resource.getrusage
  solver          per-query statistics for every solver call:
                  - angr state.solver calls (satisfiable, eval, eval_upto, min, max, unique, ...): count, total CPU s,
                    total wall s, largest single query CPU s
                  - claripy.Solver objects created by the comparison (satisfiable / eval / ...): same
  steps           angr steps per side (copied from the record's side flags)
The checker's own limits stay wall-clock (60 s / 20 s per query / kill at budget + 20 s); these fields let a curve be
drawn against CPU time instead.
"""
import json
import resource
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

import importlib  # noqa: E402

C = importlib.import_module("funcprove_x64.checker")
from angr.state_plugins.solver import SimSolver  # noqa: E402

STATS = {}


def _acc(kind, cpu, wall):
    s = STATS.setdefault(kind, {"n": 0, "cpu_s": 0.0, "wall_s": 0.0, "max_cpu_s": 0.0})
    s["n"] += 1
    s["cpu_s"] += cpu
    s["wall_s"] += wall
    s["max_cpu_s"] = max(s["max_cpu_s"], cpu)


def _wrap_method(cls, name, kind):
    orig = getattr(cls, name, None)
    if orig is None:
        return

    def w(self, *a, **k):
        c0, t0 = time.process_time(), time.time()
        try:
            return orig(self, *a, **k)
        finally:
            _acc(kind, time.process_time() - c0, time.time() - t0)
    setattr(cls, name, w)


# angr's solver plugin: the public query methods (nested calls are counted once at the outermost level)
_DEPTH = [0]


def _wrap_outer(cls, name, kind):
    orig = getattr(cls, name, None)
    if orig is None:
        return

    def w(self, *a, **k):
        if _DEPTH[0]:
            return orig(self, *a, **k)
        _DEPTH[0] += 1
        c0, t0 = time.process_time(), time.time()
        try:
            return orig(self, *a, **k)
        finally:
            _DEPTH[0] -= 1
            _acc(kind, time.process_time() - c0, time.time() - t0)
    setattr(cls, name, w)


for _m in ("satisfiable", "eval", "eval_upto", "eval_one", "eval_atmost", "eval_atleast", "min", "max", "unique",
           "solution", "is_true", "is_false"):
    _wrap_outer(SimSolver, _m, "state.solver")


class _TimedSolver:
    """Proxy for claripy.Solver used by the comparison: every query timed, behaviour delegated."""
    def __init__(self, *a, **k):
        self._s = _RealSolver(*a, **k)

    def __getattr__(self, name):
        attr = getattr(self._s, name)
        if name in ("satisfiable", "eval", "batch_eval", "max", "min", "solution", "is_true", "is_false") and callable(attr):
            def w(*a, **k):
                c0, t0 = time.process_time(), time.time()
                try:
                    return attr(*a, **k)
                finally:
                    _acc("comparison", time.process_time() - c0, time.time() - t0)
            return w
        return attr


_RealSolver = C.claripy.Solver


class _ClaripyShim:
    """checker_v03 refers to claripy.Solver through the module object; route only that name to the proxy."""
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name == "Solver":
            return _TimedSolver
        return getattr(self._real, name)


def main():
    spec = json.load(open(sys.argv[1]))
    C.claripy = _ClaripyShim(C.claripy)
    t0 = time.time()
    rec = C.check(spec)
    ru = resource.getrusage(resource.RUSAGE_SELF)
    rec["cpu_s"] = round(ru.ru_utime + ru.ru_stime, 3)
    rec["measure_wall_s"] = round(time.time() - t0, 3)
    rec["solver"] = {k: {kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in v.items()} for k, v in STATS.items()}
    rec["steps"] = {k: v.get("steps") for k, v in (rec.get("sides") or {}).items()}
    rec["launcher"] = "measure_v03.py"
    json.dump(rec, open(sys.argv[2], "w"), indent=1, default=str)
    print(rec["pair_id"], rec["verdict"], rec["reason"], rec["time_s"], "cpu", rec["cpu_s"])


if __name__ == "__main__":
    main()
