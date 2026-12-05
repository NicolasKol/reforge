"""Build variant programs and pair specs for the five experiment families.

Families (truth by construction):
  xopt      same function, O0 vs O1/O2/O3 (original binaries)              -> same
  rebuild   same function, original binary vs program rebuilt from source  -> same (code is bit-identical)
  rename    original vs program with the function's params/locals renamed
            and independent local declarations reordered                    -> same
  diff      two different functions of the same program, same prototype     -> different
  mutant    original vs program with one mutation in the function           -> different, unless
            the mutant is equivalent (screened by TCE: identical loadable program image; identical
            function bytes alone are NOT enough -- a mutated initialiser can live in .rodata)

python pairs.py build-variants <data> [--levels O0,O2] [--per-func 4] [--sample N]
python pairs.py specs <data> [--sample N] > writes <data>/pairs/<set>.jsonl
"""
import argparse
import hashlib
import json
import random
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from bench.harness.checker import builder
from bench.harness.checker import discover
from bench.harness.checker import functable as ft
from bench.harness.checker import variants
from elftools.elf.elffile import ELFFile

ART = Path(__import__("os").environ.get("PROOF_ART", "/art/synthetic"))
BUDGET = {"time_s": 60, "mem_mb": 700, "visit_bound": 4, "max_states": 3000, "solver_timeout_ms": 20000,
          "addr_limit": 256, "explore_share": 0.6}


def h(s):
    return hashlib.sha1(s.encode()).hexdigest()[:10]


def elf_info(binp):
    with open(binp, "rb") as fh:
        elf = ELFFile(fh)
        syms = discover.symbols(elf)
        funcs, vars_ = discover.dwarf_info(elf) if elf.has_dwarf_info() else ([], [])
        imports = sorted(s.name for s in elf.get_section_by_name(".dynsym").iter_symbols()
                         if s.name and s["st_shndx"] == "SHN_UNDEF")
    return {"symbols": syms, "dwarf_funcs": funcs, "imports": imports}


def image_digest(binp):
    """Hash of all loadable sections except the build-id note: the program image (for TCE)."""
    with open(binp, "rb") as fh:
        elf = ELFFile(fh)
        hs = hashlib.sha256()
        for sec in elf.iter_sections():
            if sec["sh_flags"] & 0x2 and sec["sh_type"] != "SHT_NOBITS" and sec.name != ".note.gnu.build-id":
                hs.update(sec.name.encode() + sec.data())
        return hs.hexdigest()


def func_bytes(binp, addr, size):
    with open(binp, "rb") as fh:
        elf = ELFFile(fh)
        for seg in elf.iter_segments():
            if seg["p_type"] == "PT_LOAD" and seg["p_vaddr"] <= addr < seg["p_vaddr"] + seg["p_filesz"]:
                off = addr - seg["p_vaddr"]
                return seg.data()[off:off + size]
    return None


def all_functions(disc):
    """[(test, key, name, decl_file, decl_line)] for every function with an O0 entry and a prototype."""
    out = []
    for test in sorted(disc):
        e0 = ft.entries(disc, test, "O0")
        for key, e in sorted(e0.items()):
            proto = ft.prototype(disc, test, key)
            if proto is None:
                continue
            _, file_, line, col, _ = key.split("|")
            out.append({"test": test, "key": key, "name": e["name"], "file": file_, "line": int(line)})
    return out


def sample(funcs, n, seed=1):
    if not n:
        return funcs
    rng = random.Random(seed)
    return sorted(rng.sample(funcs, min(n, len(funcs))), key=lambda f: f["key"])


# ------------------------------------------------------------------ variant builds
def _build_variant(job):
    test, kind, vid, file_, new_src, levels, data, meta = job
    vdir = Path(data) / "variants" / test / kind / vid
    done = vdir / "meta.json"
    if done.exists():
        return json.loads(done.read_text())
    srcdir = vdir / "src"
    if srcdir.exists():
        shutil.rmtree(srcdir)
    shutil.copytree(ART / test / "src", srcdir)
    (srcdir / file_).write_bytes(new_src)
    rec = json.load(open(ART / test / "build_receipt.json"))
    meta = dict(meta, test=test, kind=kind, vid=vid, builds={})
    for lv in levels:
        root = Path("/tmp/vbuild") / f"{test}_{kind}_{vid}_{lv}"
        binp, log = builder.build(srcdir, test, lv, "debug", vdir / lv, builder.units_of(rec), root=root)
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(vdir / lv / "obj", ignore_errors=True)
        meta["builds"][lv] = {"ok": binp is not None, "bin": str(binp) if binp else None,
                              "log": None if binp else log}
    done.write_text(json.dumps(meta, indent=1))
    return meta


def variant_jobs(disc, funcs, data, levels, per_func, seed):
    jobs = []
    for f in funcs:
        src = (ART / f["test"] / "src" / f["file"]).read_bytes()
        fid = h(f["key"])
        out, info = variants.rename_reorder(src, f["name"], f["line"], f"rename|{seed}|{f['key']}")
        if out is not None and out != src:
            jobs.append((f["test"], "rename", fid, f["file"], out, levels, data,
                         {"key": f["key"], "info": info}))
        ms, nsites = variants.mutants(src, f["name"], f["line"], per_func, f"mutant|{seed}|{f['key']}")
        for i, (site, msrc) in enumerate(ms):
            jobs.append((f["test"], "mutant", f"{fid}_{i}", f["file"], msrc, levels, data,
                         {"key": f["key"], "site": site, "n_sites": nsites}))
    return jobs


# ------------------------------------------------------------------ specs
def side_orig(disc, test, level, addr):
    return ft.side_info(disc, test, level, str(ART / test / level / "stripped" / "bin" / test), addr)


def side_from_elf(info, binp, addr):
    objs = [{"name": s["name"], "addr": s["addr"], "size": s["size"], "section": s["section"]}
            for s in info["symbols"] if s["type"] == "STT_OBJECT"]
    streams = {s["name"].split("@")[0]: s["addr"] for s in info["symbols"] if s["type"] == "STT_OBJECT" and s["name"].split("@")[0] in ("stdout", "stderr")}
    funcs = [{"name": s["name"], "addr": s["addr"], "size": s["size"]} for s in info["symbols"] if s["type"] == "STT_FUNC"]
    return {"binary": str(binp), "addr": addr, "imports": info["imports"], "objects": objs, "streams": streams, "functions": funcs}


def variant_entry(info, f):
    for d in info["dwarf_funcs"]:
        if d["name"] == f["name"] and d["decl_line"] == f["line"] and Path(d["decl_file"] or "").name == f["file"] and d["low_pc"]:
            syms = [s for s in info["symbols"] if s["type"] == "STT_FUNC" and s["name"] == f["name"] and s["addr"] == d["low_pc"]]
            if syms:
                return syms[0]
    # optimised builds: the out-of-line copy is named only via DW_AT_abstract_origin; fall back to a
    # unique symbol of that name in .text (ambiguous static duplicates are left unpaired)
    syms = [s for s in info["symbols"] if s["type"] == "STT_FUNC" and s["name"] == f["name"] and s["section"] == ".text"]
    return syms[0] if len(syms) == 1 else None


def make_spec(pid, family, disc, test, proto, sa, sb, globs, truth, extra=None):
    sa = dict(sa, globals=globs)
    sb = dict(sb, globals=globs)
    return dict({"pair_id": pid, "family": family, "test": test, "truth": truth, "proto": proto,
                 "sides": {"A": sa, "B": sb}, "budget": BUDGET}, **(extra or {}))


def specs(disc, funcs, data, levels_x=("O1", "O2", "O3"), levels_v=("O0", "O2"), seed=1, families=None, mutant_idx=None):
    out = []
    keys = {f["key"] for f in funcs}
    rng = random.Random(seed)
    fam = set(families or ["xopt", "rebuild", "rename", "diff", "mutant"])
    for test in sorted({f["test"] for f in funcs}):
        e = {lv: ft.entries(disc, test, lv) for lv in ("O0", "O1", "O2", "O3")}
        tf = [f for f in funcs if f["test"] == test]
        for f in tf:
            key = f["key"]
            proto = ft.prototype(disc, test, key)
            if "xopt" in fam:
                for lv in levels_x:
                    if key in e[lv]:
                        globs, amb = ft.match_globals(disc, test, "O0", lv)
                        out.append(make_spec(f"xopt|{key}|O0~{lv}", "xopt", disc, test, proto,
                                             side_orig(disc, test, "O0", e["O0"][key]["addr"]),
                                             side_orig(disc, test, lv, e[lv][key]["addr"]), globs, "same",
                                             {"levels": ["O0", lv], "ambiguous_globals": amb}))
            if "rebuild" in fam:
                for lv in levels_v:
                    if key not in e[lv]:
                        continue
                    rb = Path(data) / "rebuild_selftest" / test / lv / "release" / "bin" / test
                    if rb.exists():
                        globs, amb = ft.match_globals(disc, test, lv, lv)
                        sb = side_orig(disc, test, lv, e[lv][key]["addr"])
                        sb["binary"] = str(rb)
                        out.append(make_spec(f"rebuild|{key}|{lv}~{lv}", "rebuild", disc, test, proto,
                                             side_orig(disc, test, lv, e[lv][key]["addr"]), sb, globs, "same",
                                             {"levels": [lv, lv]}))
            for kind in ("rename", "mutant"):
                if kind not in fam:
                    continue
                vroot = Path(data) / "variants" / test / kind
                if not vroot.exists():
                    continue
                for vdir in sorted(vroot.glob(h(key) + "*")):
                    meta = json.loads((vdir / "meta.json").read_text())
                    if meta["key"] != key:
                        continue
                    if kind == "mutant" and mutant_idx is not None and int(meta["vid"].rsplit("_", 1)[1]) not in mutant_idx:
                        continue
                    for lv in levels_v:
                        b = meta["builds"].get(lv)
                        if key not in e[lv]:
                            continue
                        if not b or not b["ok"]:
                            out.append({"pair_id": f"{kind}|{key}|{lv}~{lv}|{meta['vid']}", "family": kind, "test": test,
                                        "skip": "variant build failed", "levels": [lv, lv], "meta": meta})
                            continue
                        info = elf_info(b["bin"])
                        ve = variant_entry(info, f)
                        if ve is None:
                            out.append({"pair_id": f"{kind}|{key}|{lv}~{lv}|{meta['vid']}", "family": kind, "test": test,
                                        "skip": "function absent in variant build", "levels": [lv, lv], "meta": meta})
                            continue
                        globs, amb = ft.match_globals(disc, test, lv, lv, sym_b=info["symbols"])
                        orig_bin = ART / test / lv / "stripped" / "bin" / test
                        ob = func_bytes(orig_bin, e[lv][key]["addr"], e[lv][key]["size"])
                        vb = func_bytes(b["bin"], ve["addr"], ve["size"])
                        tce_func = (ob == vb)
                        tce = image_digest(ART / test / lv / "debug" / "bin" / test) == image_digest(b["bin"])
                        truth = "same" if kind == "rename" else ("same(TCE)" if tce else "different")
                        out.append(make_spec(f"{kind}|{key}|{lv}~{lv}|{meta['vid']}", kind, disc, test, proto,
                                             side_orig(disc, test, lv, e[lv][key]["addr"]),
                                             side_from_elf(info, b["bin"], ve["addr"]), globs, truth,
                                             {"levels": [lv, lv], "variant": {k: meta[k] for k in meta if k in ("site", "info", "n_sites", "vid")},
                                              "tce_identical_image": tce, "same_function_bytes": tce_func}))
            if "diff" in fam:
                for lv in levels_v:
                    if key not in e[lv]:
                        continue
                    sig = ft.proto_sig(proto)
                    cands = [g for g in sorted(e[lv]) if g != key and g in e["O0"]
                             and (ft.prototype(disc, test, g) is not None) and ft.proto_sig(ft.prototype(disc, test, g)) == sig]
                    if not cands:
                        continue
                    g = rng.choice(cands)
                    globs, amb = ft.match_globals(disc, test, lv, lv)
                    binp = ART / test / lv / "stripped" / "bin" / test
                    same_code = func_bytes(binp, e[lv][key]["addr"], e[lv][key]["size"]) ==                         func_bytes(binp, e[lv][g]["addr"], e[lv][g]["size"])
                    # different names do not imply different behaviour: identical code bytes (position-
                    # independent here only if no relative call/jump leaves the function) => same
                    truth_d = "same(identical code)" if same_code else "different"
                    out.append(make_spec(f"diff|{key}|{lv}~{lv}|{g.split('|')[-1]}", "diff", disc, test, proto,
                                         side_orig(disc, test, lv, e[lv][key]["addr"]),
                                         side_orig(disc, test, lv, e[lv][g]["addr"]), globs, truth_d,
                                         {"levels": [lv, lv], "partner": g, "same_function_bytes": same_code}))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("data")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--per-func", type=int, default=4)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--set", default="all")
    ap.add_argument("--families", default=None)
    ap.add_argument("--mutants", default=None, help="comma list of mutant indices to include, e.g. 0,1")
    a = ap.parse_args()
    data = Path(a.data)
    disc = ft.load_discovery(data / "discovery" / "discovery.json")
    funcs = sample(all_functions(disc), a.sample)
    if a.cmd == "build-variants":
        jobs = variant_jobs(disc, funcs, str(data), ["O0", "O2"], a.per_func, 1)
        print(f"{len(jobs)} variant builds for {len(funcs)} functions", flush=True)
        with ProcessPoolExecutor(a.workers) as ex:
            res = list(ex.map(_build_variant, jobs))
        bad = [r for r in res if not all(b["ok"] for b in r["builds"].values())]
        print(f"built {len(res)}; failed builds: {len(bad)}")
    elif a.cmd == "specs":
        sp = specs(disc, funcs, str(data), families=a.families.split(",") if a.families else None,
                   mutant_idx={int(x) for x in a.mutants.split(",")} if a.mutants else None)
        # run order: all cross-level pairs first, then the other families; each part in seeded random
        # order, so a partial run is a random sample within each part
        x = [q for q in sp if q["family"] == "xopt"]
        o = [q for q in sp if q["family"] != "xopt"]
        random.Random(f"order2|{a.set}").shuffle(x)
        random.Random(f"order2|{a.set}-rest").shuffle(o)
        sp = x + o
        (data / "pairs").mkdir(exist_ok=True)
        with open(data / "pairs" / f"{a.set}.jsonl", "w") as fh:
            for s in sp:
                fh.write(json.dumps(s) + "\n")
        from collections import Counter
        print(Counter((s["family"], "skip" if "skip" in s else s.get("truth")) for s in sp))


if __name__ == "__main__":
    main()
