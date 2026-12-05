"""Which PROVED records read writable image data? (2026-12-03, CHECKER_04.md 6.4). Analysis tool; imports
checker_pe_v04.py unchanged.

    python global_reads.py <pairs.jsonl> <records dir> <out.jsonl> [verdict ...]      (default verdict PROVED)

For each record with the given verdict: both sides explored exactly as checker.check explores (0.4's side, the
record's budget, memory 1800 MB), with a read breakpoint that collects the concrete addresses read inside a writable
image section (.data incl. .bss). A PROVED whose sides read no writable image byte does not depend on the
initial-image assumption for globals; one that reads some holds for initial global values only.
"""
import json
import os
import sys

from funcprove_x64 import checker_pe_v04 as V
from funcprove_x64.checker_pe_v04 import C


class SideR(V.PESide04):
    def make_state(self):
        st = super().make_state()
        st.globals["greads"] = frozenset()
        st.inspect.b("mem_read", when=V.angr.BP_AFTER, action=self._r)
        # the /GS cookie (load-config SecurityCookie) is read by every function with a stack cookie; it feeds only
        # the cookie check, so it is counted separately
        if not hasattr(self, "cookie"):
            self.cookie = None
            try:
                import pefile
                pe = pefile.PE(self.spec["binary"], fast_load=True)
                pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_LOAD_CONFIG"]])
                self.cookie = pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie
                pe.close()
            except Exception:  # noqa
                pass
        return st

    def _r(self, s):
        a = s.inspect.mem_read_address
        ln = s.inspect.mem_read_length
        if a is None:
            return
        try:
            av = a if isinstance(a, int) else (s.solver.eval(a) if not a.symbolic else None)
        except Exception:  # noqa
            av = None
        cands = [av] if av is not None else []
        if av is None:
            try:
                cands = s.solver.eval_upto(a, 17)
            except Exception:  # noqa
                return
        n = ln if isinstance(ln, int) else 8
        hit = set()
        for x in cands:
            for nm, lo, hi, ex, wr in self.layout.secs:
                if wr and lo <= x < hi:
                    hit.update(range(x, x + (n or 1)))
        if hit:
            s.globals["greads"] = s.globals["greads"] | frozenset(hit)


def main():
    pairs, recdir, outp = sys.argv[1:4]
    want = set(sys.argv[4:]) or {"PROVED"}
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(pairs)}
    done = {json.loads(l)["pair_id"] for l in open(outp)} if os.path.exists(outp) else set()
    C.Side = SideR
    C.time = V.CLOCK
    for f in sorted(os.listdir(recdir)):
        r = json.load(open(os.path.join(recdir, f)))
        if r["verdict"] not in want or r["pair_id"] in done or r["pair_id"] not in specs:
            continue
        spec = specs[r["pair_id"]]
        budget = dict(spec["budget"], mem_mb=1800)
        inputs = {}
        out = {"pair_id": r["pair_id"], "verdict": r["verdict"], "code": spec.get("route_info", {}).get("code")}
        t0 = V.CLOCK.time()
        for nm, share in (("A", 0.6), ("B", 0.85)):
            sd = SideR(spec["sides"][nm], spec["proto"], nm, budget, inputs)
            sd.load()
            try:
                sd.explore(V.CLOCK.time() + budget["time_s"] * share)
                out[f"explore_{nm}"] = "ok"
            except Exception as e:  # noqa
                out[f"explore_{nm}"] = f"{type(e).__name__}"
            rd = set()
            for s in sd.completed:
                rd |= set(s.globals.get("greads", ()))
            ck = set(range(sd.cookie, sd.cookie + 8)) if sd.cookie else set()
            out[f"cookie_{nm}"] = hex(sd.cookie) if sd.cookie else None
            out[f"cookie_read_{nm}"] = bool(rd & ck)
            rd -= ck
            out[f"writable_bytes_read_{nm}"] = len(rd)
            out[f"first_addrs_{nm}"] = [hex(a) for a in sorted(rd)[:12:4]]
            out[f"paths_{nm}"] = len(sd.completed)
            del sd, rd
            __import__("gc").collect()
        out["time_s"] = round(V.CLOCK.time() - t0, 1)
        with open(outp, "a", newline="\n") as fo:
            fo.write(json.dumps(out) + "\n")
        print(r["pair_id"], out["writable_bytes_read_A"], out["writable_bytes_read_B"], flush=True)


if __name__ == "__main__":
    main()
