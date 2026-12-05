"""Off-the-shelf arm: Faultless (source-level equivalence, github.com/squaresLab/faultless) on the
source-level pairs of a pair set (families rename, mutant, diff).

python faultless_arm.py <data> <set> [--timeout 60] [--workers 1]      (inside proofcheck/faultless:dev)

Faultless works on C text, so a pair is a pair of sources, independent of the optimisation level:
the O0 and O2 pairs of one variant share one Faultless verdict. For each side the translation unit
that defines the function is preprocessed with stand-in libc headers (faultless_inc/, declarations
only) and reduced to its top-level declarations plus the target function (other function bodies
become prototypes). Faultless then runs in its own process with a wall-clock limit.

Verdicts recorded as Faultless gives them:
  EQUIVALENT     compare(...).equivalent() is True (Faultless: equivalent on all inputs)
  NOT_SHOWN      Faultless returned a non-equivalence reason ("unable to show"; not a refutation)
  CRASHED        Faultless raised (parse / type / unsupported construct); exception class recorded
  TIMEOUT        wall-clock limit reached
  PREP_FAILED    the input could not be prepared (preprocessor or function not found)
Results: <data>/faultless/<set>.jsonl (resumable).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ART = Path(os.environ.get("PROOF_ART", "/art/synthetic"))
FAULTLESS_COMMIT = "059023d874f4103b5e645a9d6d6ddbdb2bbb6da0"


# --------------------------------------------------------------------------- input preparation
def preprocess(src_dir, decl_file):
    """Preprocessed text of the unit that defines functions of decl_file (a .c, or a header)."""
    with tempfile.TemporaryDirectory() as td:
        if decl_file.endswith(".h"):
            tu = Path(td) / "tu.c"
            tu.write_text(f'#include "{decl_file}"\n')
        else:
            tu = Path(src_dir) / decl_file
        r = subprocess.run(["gcc", "-E", "-P", "-std=c11", "-nostdinc", "-I", str(HERE / "faultless_inc"),
                            "-I", str(src_dir), str(tu)], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError("preprocessor: " + r.stderr.strip()[:300])
    return r.stdout


def _fn_name(node):
    d = node.child_by_field_name("declarator")
    while d is not None and d.type != "function_declarator":
        d = d.child_by_field_name("declarator")
    if d is None:
        return None
    ident = d.child_by_field_name("declarator")
    while ident is not None and ident.type not in ("identifier",):
        ident = ident.child_by_field_name("declarator")
    return ident.text.decode() if ident is not None else None


def reduce_unit(text, target):
    """Top-level declarations + the target definition; other definitions become prototypes."""
    import tree_sitter_c as tsc
    from tree_sitter import Language, Parser
    parser = Parser(Language(tsc.language()))
    src = text.encode()
    root = parser.parse(src).root_node
    # Faultless rejects a second declaration of one function, including prototype + definition
    out, found, protos = [], False, {target}
    for n in root.children:
        if n.type == "function_definition":
            nm = _fn_name(n)
            if nm == target and not found:
                out.append(src[n.start_byte:n.end_byte].decode())
                found = True
            elif nm not in protos:
                protos.add(nm)
                body = n.child_by_field_name("body")
                out.append(src[n.start_byte:body.start_byte].decode().rstrip() + ";")
        elif n.type == "declaration" and _fn_name(n):
            nm = _fn_name(n)
            if nm not in protos:
                protos.add(nm)
                out.append(src[n.start_byte:n.end_byte].decode())
        else:
            out.append(src[n.start_byte:n.end_byte].decode())
    if not found:
        raise RuntimeError(f"function {target} not found in unit")
    return "\n".join(out) + "\n"


def reduce_side(src_dir, file_, fn, other_unit=False):
    """As reduce_unit, but if fn is not defined in file_ (a diff partner), search the other units.
    other_unit: the partner has the target's name (a static function of another unit), skip file_."""
    if not other_unit:
        try:
            return reduce_unit(preprocess(src_dir, file_), fn)
        except RuntimeError as e:
            if "not found" not in str(e):
                raise
    for f in sorted(Path(src_dir).iterdir()):
        if f.name != file_ and f.suffix in (".c", ".h"):
            try:
                return reduce_unit(preprocess(src_dir, f.name), fn)
            except RuntimeError:
                continue
    raise RuntimeError(f"function {fn} not found in any unit")


def source_pairs(data, set_):
    """Unique source-level pairs: (family, test, key, left dir, right dir, file, left fn, right fn, variant)."""
    seen = {}
    for line in open(Path(data) / "pairs" / f"{set_}.jsonl"):
        s = json.loads(line)
        fam = s["family"]
        if fam not in ("rename", "mutant", "diff") or s.get("skip"):
            continue
        p = s["pair_id"].split("|")
        test, file_, name, extra = p[1], p[2], p[5], p[7]
        key = "|".join(p[1:6])
        if fam == "diff":
            sid = f"diff|{key}|{extra}"
            item = (fam, test, key, str(ART / test / "src"), str(ART / test / "src"), file_, name, extra, extra)
        else:
            sid = f"{fam}|{key}|{extra}"
            item = (fam, test, key, str(ART / test / "src"), str(Path(data) / "variants" / test / fam / extra / "src"),
                    file_, name, name, extra)
        seen.setdefault(sid, (item, s.get("truth")))
    return seen


# --------------------------------------------------------------------------- one comparison (own process)
def one(job_path):
    job = json.loads(Path(job_path).read_text())
    from faultless import compare
    t0 = time.time()
    try:
        c = compare(job["left"], job["right"], job["lfn"], job["rfn"])
        reason = c.explain_nonequivalence()
        res = {"verdict": "EQUIVALENT" if reason is None else "NOT_SHOWN", "reason": None if reason is None else str(reason)[:400]}
    except Exception as e:  # noqa
        res = {"verdict": "CRASHED", "reason": f"{type(e).__name__}: {str(e)[:300]}"}
    res["time_s"] = round(time.time() - t0, 3)
    print(json.dumps(res))


def run_pair(sid, item, truth, timeout):
    fam, test, key, ldir, rdir, file_, lfn, rfn, variant = item
    rec = {"sid": sid, "family": fam, "test": test, "key": key, "variant": variant, "truth": truth,
           "tool": "faultless", "commit": FAULTLESS_COMMIT, "timeout_s": timeout}
    try:
        left = reduce_unit(preprocess(ldir, file_), lfn)
        right = reduce_side(rdir, file_, rfn, other_unit=(fam == "diff" and rfn == lfn))
    except Exception as e:  # noqa
        rec.update(verdict="PREP_FAILED", reason=f"{type(e).__name__}: {str(e)[:300]}", time_s=0)
        return rec
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump({"left": left, "right": right, "lfn": lfn, "rfn": rfn}, fh)
        jp = fh.name
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(Path(__file__)), "one", jp], capture_output=True, text=True, timeout=timeout)
        lines = [l for l in r.stdout.splitlines() if l.startswith("{")]
        if lines:
            rec.update(json.loads(lines[-1]))
        else:
            rec.update(verdict="CRASHED", reason=f"process rc={r.returncode}: {r.stderr.strip()[-300:]}",
                       time_s=round(time.time() - t0, 3))
    except subprocess.TimeoutExpired:
        rec.update(verdict="TIMEOUT", reason=f"wall clock {timeout} s", time_s=timeout)
    finally:
        os.unlink(jp)
    return rec


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "one":
        return one(sys.argv[2])
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("set")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    out = Path(a.data) / "faultless" / f"{a.set}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(l)["sid"] for l in open(out)} if out.exists() else set()
    pairs = source_pairs(a.data, a.set)
    todo = [(sid, it, tr) for sid, (it, tr) in sorted(pairs.items()) if sid not in done]
    if a.limit:
        todo = todo[: a.limit]
    print(f"{len(pairs)} source pairs, {len(todo)} to run", flush=True)
    with ThreadPoolExecutor(a.workers) as ex, open(out, "a", newline="\n") as fh:
        for i, rec in enumerate(ex.map(lambda t: run_pair(*t, a.timeout), todo), 1):
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            if i % 25 == 0:
                print(f"{i}/{len(todo)}", flush=True)
    print("finished", flush=True)


if __name__ == "__main__":
    main()
