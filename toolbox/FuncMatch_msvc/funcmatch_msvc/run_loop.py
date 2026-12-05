"""
run_loop.py - one command: analyst copies in, claims out.

    python run_loop.py <analyst dir> <out dir> [--configs P,noltcg,...] [--old 15.2 --new 15.3]
                       [--match-params JSON] [--ident-params JSON] [--cross-config P:noicf,...]

<analyst dir> holds one folder per <release>_<config> with target.exe (the README layout).
For every configuration present in both releases it writes to <out dir>/<old>_<new>_<cfg>/:
  pairs.jsonl                   every pair with its evidence, pattern and confidence class (tool output)
  claims_pairs.jsonl            function_pair claims on the new build (route = matcher evidence pattern)
  claims_pairs_conf.jsonl       the same pairs, route = confidence class (for the per-class table)
  claims_keys.jsonl             function_pair claims made by identical identity keys (goal two)
  claims_names_<rel>.jsonl      plain-name claims (constructors / destructors) for each build
  run.json                      parameters, step counts, timings, input hashes
Nothing is graded here; grade.py does that and counts every consultation.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import time
from pathlib import Path

from funcmatch_msvc import extract
from funcmatch_msvc import ident
from funcmatch_msvc import match

CACHE_DEFAULT = Path(os.environ.get("FUNCMATCH_CACHE") or "funcmatch_cache")
NAME_ROUTES_KEPT = {"ctor:single", "ctor:order", "dtor:deleter-same", "dtor:deleter-derived", "dtor:order"}


def pair_claim(sha_new, b, sha_old, a, route, attrs):
    return {"binary_sha256": sha_new, "kind": "function_pair", "address": int(b), "value": None, "route": route,
            "attrs": dict(attrs, counterpart={"binary_sha256": sha_old, "address": int(a)})}


def write_jsonl(p, rows):
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


HASH_ROUTES = ["vslot", "str", "strtab", "vtst", "imp", "callee", "only", "cref", "tab", "hash"]


def key_conf(route, depth):
    """Fixed rule over the key's route and depth (recorded evidence), not judged."""
    if depth == 0 and route in ("vslot", "str", "vtst", "hash"):
        return "GOLD"
    if depth <= 2 and route not in ("strtab",):
        return "SILVER"
    return "BRONZE"


def key_claims(dA, dB, iparams):
    shaA, shaB = dA["meta"]["sha256"], dB["meta"]["sha256"]
    kA, kB = ident.compute_keys(dA, iparams), ident.compute_keys(dB, iparams)
    byA = {}
    for e, kl in kA.items():
        for k, r, dpt in kl:
            byA[k] = (e, r, dpt)
    rows = []
    for e, kl in kB.items():
        # one claim per function: the shortest matching key (lowest depth) decides the route
        for k, r, dpt in sorted(kl, key=lambda x: (x[2], len(x[0]))):
            if k in byA:
                rows.append(pair_claim(shaB, e, shaA, byA[k][0], "key:%s:d%d" % (r, dpt),
                                       {"key": k[:200], "evidence": key_conf(r, dpt)}))
                break
    return rows, {"functions_with_key_old": len(kA), "functions_with_key_new": len(kB), "key_pairs": len(rows),
                  "by_route": dict(collections.Counter(r["route"] for r in rows))}


def matcher_claims(A, B, mparams, shaA, shaB):
    m = match.Matcher(A, B, mparams).run()
    P = m.pairs()
    step_rows = [pair_claim(shaB, p["b"], shaA, p["a"], "step:" + p["step"], {"evidence": p["pattern"], "conf": p["conf"]}) for p in P]
    conf_rows = [pair_claim(shaB, p["b"], shaA, p["a"], "conf:" + p["conf"], {"evidence": "step:" + p["step"]}) for p in P]
    fc = getattr(m, "fuzzy_candidates", {})
    curve = [pair_claim(shaB, b, shaA, a, "fuzzybin:%.1f" % (min(int(sc * 10), 9) / 10),
                        {"score": round(sc, 3), "evidence": "paired" if m.ab.get(a) == b else "not-paired"})
             for (a, b), sc in fc.items()]
    return m, P, step_rows, conf_rows, curve


def run_pair(dA, dB, outdir, mparams=None, iparams=None, log=print, tag=""):
    """Frozen tool set. Files (all claims on the newer build, counterpart in the older build):
      claims_pairs_step.jsonl    matcher, route = producing step, attrs.evidence = evidence pattern
      claims_pairs_conf.jsonl    same pairs, route = confidence class
      claims_pairs_noO_step.jsonl  matcher without the order step (no reliance on link order)
      claims_fuzzy_curve.jsonl   every mutual-best fuzzy candidate at the fuzzy step, by score bin
      claims_fuzzy_alone.jsonl   fuzzy as the only matcher after vslot anchors, threshold 0, by score bin
      claims_keys.jsonl          goal two, structural keys (no code hash)
      claims_keys_hash.jsonl     goal two, structural keys + unique masked-code hash
      claims_names_<folder>.jsonl  constructor / destructor names on each build"""
    outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    mparams = dict(mparams or {})
    iparams = dict(iparams or {})
    A, B = match.Side(dA, "A"), match.Side(dB, "B")
    shaA, shaB = dA["meta"]["sha256"], dB["meta"]["sha256"]
    m, P, step_rows, conf_rows, curve = matcher_claims(A, B, mparams, shaA, shaB)
    write_jsonl(outdir / "pairs.jsonl", P)
    write_jsonl(outdir / "claims_pairs_step.jsonl", step_rows)
    write_jsonl(outdir / "claims_pairs_conf.jsonl", conf_rows)
    write_jsonl(outdir / "claims_fuzzy_curve.jsonl", curve)
    steps_noO = [x for x in mparams.get("steps", match.DEFAULTS["steps"]) if x != "O"]
    m2, P2, step2, _, _ = matcher_claims(A, B, dict(mparams, steps=steps_noO), shaA, shaB)
    write_jsonl(outdir / "claims_pairs_noO_step.jsonl", step2)
    m3, _, _, _, curve3 = matcher_claims(A, B, dict(mparams, steps=["V", "F"], fuzzy_t=0.0), shaA, shaB)
    write_jsonl(outdir / "claims_fuzzy_alone.jsonl", curve3)
    krows, kinfo = key_claims(dA, dB, iparams)
    write_jsonl(outdir / "claims_keys.jsonl", krows)
    krows2, kinfo2 = key_claims(dA, dB, dict(iparams, routes=HASH_ROUTES))
    write_jsonl(outdir / "claims_keys_hash.jsonl", krows2)
    names = {}
    for d in (dA, dB):
        rows = []
        for e, name, ev in ident.ctor_dtor_names(d):
            r = "%s:%s" % (ev["kind"], ev["how"])
            if r not in NAME_ROUTES_KEPT:
                continue
            rows.append({"binary_sha256": d["meta"]["sha256"], "kind": "function_name", "address": e, "value": name,
                         "route": "ctordtor:" + r, "attrs": ev})
        write_jsonl(outdir / ("claims_names_%s.jsonl" % d["meta"]["folder"]), rows)
        names[d["meta"]["folder"]] = dict(collections.Counter(r["route"] for r in rows))
    info = {"old": dA["meta"]["folder"], "new": dB["meta"]["folder"], "sha_old": shaA, "sha_new": shaB,
            "functions_old": len(A.entries), "functions_new": len(B.entries),
            "matcher": {"pairs": len(P), "steps": m.log, "by_step": dict(collections.Counter(p["step"] for p in P)),
                        "by_conf": dict(collections.Counter(p["conf"] for p in P)), "params": m.p},
            "matcher_noO": {"pairs": len(P2), "steps": m2.log},
            "fuzzy_alone": {"candidates": len(curve3)},
            "keys": kinfo, "keys_hash": kinfo2, "ident_params": dict(ident.DEFAULTS, **iparams), "names": names,
            "seconds": round(time.time() - t0, 1)}
    (outdir / "run.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    log("%s %s -> %s: matcher %d (no order step %d) of %d/%d functions, keys %d (+hash %d), %.0fs" % (
        tag, info["old"], info["new"], len(P), len(P2), info["functions_old"], info["functions_new"], len(krows),
        len(krows2), info["seconds"]))
    return info


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("analyst_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--configs", default="")
    ap.add_argument("--old", default="15.2")
    ap.add_argument("--new", default="15.3")
    ap.add_argument("--cross-config", default="", help="same release, two configurations: REL:CFG1:CFG2,...")
    ap.add_argument("--pairs", default="", help="explicit folder pairs OLDFOLDER:NEWFOLDER,... (any two builds)")
    ap.add_argument("--match-params", default="{}")
    ap.add_argument("--ident-params", default="{}")
    ap.add_argument("--cache", default=str(CACHE_DEFAULT))
    a = ap.parse_args(argv)
    an, out = Path(a.analyst_dir), Path(a.out_dir)
    mp, ip = json.loads(a.match_params), json.loads(a.ident_params)
    folders = {p.name: p / "target.exe" for p in an.iterdir() if (p / "target.exe").exists()}
    cfgs = [c for c in a.configs.split(",") if c] or ([] if a.pairs else sorted({f.split("_", 1)[1] for f in folders}))
    for cfg in cfgs:
        fa, fb = "%s_%s" % (a.old, cfg), "%s_%s" % (a.new, cfg)
        if fa not in folders or fb not in folders:
            print("skip", cfg)
            continue
        dA = extract.load_or_extract(folders[fa], a.cache)
        dB = extract.load_or_extract(folders[fb], a.cache)
        run_pair(dA, dB, out / ("%s_%s_%s" % (a.old, a.new, cfg)), mp, ip, tag="release")
        del dA, dB
    for spec in [s for s in a.pairs.split(",") if s]:
        f1, f2 = spec.split(":")
        dA = extract.load_or_extract(folders[f1], a.cache)
        dB = extract.load_or_extract(folders[f2], a.cache)
        run_pair(dA, dB, out / ("pair_%s__%s" % (f1, f2)), mp, ip, tag="pair")
        del dA, dB
    for spec in [s for s in a.cross_config.split(",") if s]:
        rel, c1, c2 = spec.split(":")
        dA = extract.load_or_extract(folders["%s_%s" % (rel, c1)], a.cache)
        dB = extract.load_or_extract(folders["%s_%s" % (rel, c2)], a.cache)
        run_pair(dA, dB, out / ("xcfg_%s_%s_%s" % (rel, c1, c2)), mp, ip, tag="cross-config")
        del dA, dB


if __name__ == "__main__":
    main()
