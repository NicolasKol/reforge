"""TRUTH SIDE run: functions executed per scripted action (one-shot breakpoints), validated."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .. import scenarios
from ..server import Server, lower_own_priority
from ..varmap import PE
from .funcov import FuncCov

EXPECT = {"set_spread": "CmdChangeSetting", "set_growth": "CmdChangeSetting", "sign": "CmdPlaceSign",
          "found_town": "CmdFoundTown", "town_growth": "CmdTownGrowthRate", "town_text": "CmdTownSetText"}
ORDER = ["noop", "noop_gs", "noop_rcon", "set_spread", "set_growth", "sign", "found_town", "town_growth", "town_text"]


def main(outcome_dir: str, build_id: str, reps: int = 2, settle: float = 2.0):
    lower_own_priority()
    od = Path(outcome_dir)
    tdir = od / "truth" / build_id
    funcs = json.loads((tdir / "functions.json").read_text())
    names = {f["rva"]: f["names"] for f in funcs}
    pe = PE(tdir / "openttd.exe")
    text = [s for s in pe.sections if s["exec"]][0]
    rvas = [f["rva"] for f in funcs if text["va"] <= f["rva"] < text["va"] + text["vsize"]]
    run = od / "truth" / build_id / "funcov" / time.strftime("FC_%Y%m%d_%H%M%S")
    srv = Server(run, od / "build" / build_id / "template", seed=12345)
    a = srv.start()
    from .. import admin as A
    a.update(A.UPD_GAMESCRIPT, A.FREQ_AUTOMATIC)
    mid = [1000]

    def gs(op):
        mid[0] += 1
        a.gamescript(dict(op, id=mid[0]))
        return a.wait_for(lambda k, f: k == "GAMESCRIPT" and f.get("json", {}).get("ack") == mid[0], 60)[2]["json"]
    for _ in range(60):
        try:
            gs({"op": "hello"}); break
        except TimeoutError:
            pass
    base = next(r.module_base for r in __import__("oside.procmem", fromlist=["ProcMem"]).ProcMem(srv.proc.pid).regions()
                if r.module == "target.exe")
    fc = FuncCov(srv.proc.pid, base, (text["va"], text["va"] + text["vsize"]))
    out = []
    try:
        for rep in range(reps):
            for kind in ORDER:
                st = scenarios.action_steps(rep, kind)[0]
                n_arm = fc.arm(rvas)
                time.sleep(settle)
                ambient = fc.take_hits()
                t0 = time.perf_counter_ns()
                if st["do"] == "gs":
                    r = gs({k: v for k, v in st.items() if k != "do"})
                elif st["do"] == "rcon":
                    r = a.rcon_collect(st["cmd"], 30)[2]
                else:
                    r = None
                time.sleep(0.5)
                d = fc.collect_and_disarm()
                hit = sorted({h[1] for h in d["hits"]})
                out.append({"kind": kind, "rep": rep, "armed": n_arm, "ambient_hits": len(ambient),
                            "action_hits": len(hit), "functions": [[h, names.get(h, ["?"])[:2]] for h in hit],
                            "result": r, "expected": EXPECT.get(kind),
                            "expected_hit": any(EXPECT.get(kind, "\0") in n for h in hit for n in names.get(h, []))})
                print(kind, rep, n_arm, len(ambient), len(hit), out[-1]["expected_hit"], flush=True)
        # validation
        val = {"expected_handler_hit": {o["kind"] + f"#{o['rep']}": o["expected_hit"] for o in out if o["expected"]},
               "placebo_command_handlers": {o["kind"] + f"#{o['rep']}": [n for h, n in o["functions"] if any(x.startswith("Cmd") for x in n)]
                                            for o in out if o["kind"].startswith("noop")}}
        by = {}
        for o in out:
            by.setdefault(o["kind"], []).append({h for h, _ in o["functions"]})
        val["rep_jaccard"] = {k: (len(v[0] & v[1]) / max(1, len(v[0] | v[1]))) if len(v) > 1 else None for k, v in by.items()}
        val["other_exceptions"] = fc.other_exceptions
    finally:
        srv.proc.kill()
        srv.stop()
    (run / "funcov.json").write_text(json.dumps({"results": out, "validation": val}, indent=1))
    print(json.dumps(val, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
