"""
rename_codediff.py - part B, step 5: explain, byte by byte, every function pair that rename_equiv.py found
not identical modulo layout (CODE_DIFFERS, SIZE_DIFFERS, REFERENCES_CHANGED_DATA).

Who calls it: a person, after rename_equiv.py.
    .venv\\Scripts\\python.exe rename_codediff.py --mapping <mapping> [--orig lab_orig --renm lab_renm]
Writes: <controls>/renamed/15.3/codediff_<mapping>.json

For each pair of equal size, every differing byte is assigned to one explanation, tried in this order:
  ADDRESS     the byte lies in a 4-byte little-endian value that, in both builds, is an RVA inside the image and
              resolves (function record or public symbol, names normalised through the mapping) to the same
              symbol and offset: an absolute address (jump-table base, jump-table entry) that moved;
  RIPREL      the byte lies in a RIP-relative displacement or relative branch target whose resolved target is
              the same symbol and offset in both builds;
  (a RIP-relative load of RVA 0 in both builds - the __ImageBase idiom of MSVC jump tables - counts as RIPREL;
   for ADDRESS and RIPREL, an address no symbol covers - a jump table, an unnamed constant - is resolved to
   the nearest symbol starting before it in the same section plus the distance)
  IMMEDIATE   the byte lies in an immediate operand of an instruction that decodes identically otherwise (the
              value differs: typically the length of a string that contains a renamed name);
  DATA_REF    the byte lies in a RIP-relative displacement whose targets are different public symbols (a
              string literal or type name whose text changed);
  UNEXPLAINED everything else.
A pair's class is the set of explanations used.  Pairs of different size are listed with their instruction
diff.
"""
from __future__ import annotations

import argparse
import collections
import json
import struct
from pathlib import Path

from bench.controls import rename_equiv as re_

CONTROLS = re_.CONTROLS


def main(argv=None):
    import capstone
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--orig", default="lab_orig")
    ap.add_argument("--renm", default="lab_renm")
    a = ap.parse_args(argv)
    mapping = json.loads(Path(a.mapping).read_text(encoding="utf-8"))
    inv = {v: k for k, v in mapping.items()}
    norm_r = re_.make_norm(inv)
    norm_o = lambda s: s or ""
    to, oo, po, _ = re_.load(a.orig)
    tr, orr, pr, _ = re_.load(a.renm)
    io, ir = re_.Image(to / "openttd.exe"), re_.Image(tr / "openttd.exe")
    size_o = io.pe.OPTIONAL_HEADER.SizeOfImage
    size_r = ir.pe.OPTIONAL_HEADER.SizeOfImage
    so, sr = re_.Symbols(oo["functions"], po, norm_o), re_.Symbols(orr["functions"], pr, norm_r)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    key = lambda f, n: n(f.get("pdb", {}).get("undecorated_name") or f["name"])
    lo = lambda f: int(f["ranges"][0]["low"], 16)
    ln = lambda f: sum(int(x["high"], 16) - int(x["low"], 16) for x in f["ranges"])
    go, gr = collections.defaultdict(list), collections.defaultdict(list)
    for f in oo["functions"]:
        go[key(f, norm_o)].append(f)
    for f in orr["functions"]:
        gr[key(f, norm_r)].append(f)
    classes = collections.Counter()
    by_origin = collections.defaultdict(collections.Counter)
    bytes_by_expl = collections.Counter()
    examples = collections.defaultdict(list)
    size_diffs = []
    for k in sorted(go):
        A, B = sorted(go[k], key=lo), sorted(gr.get(k, []), key=lo)
        for fa, fb in zip(A, B):
            ra, rb, la, lb = lo(fa), lo(fb), ln(fa), ln(fb)
            ba, bb = io.data(ra, la), ir.data(rb, lb)
            if la != lb:
                da = [(i.mnemonic, i.op_str) for i in md.disasm(ba, ra)]
                db = [(i.mnemonic, i.op_str) for i in md.disasm(bb, rb)]
                first = next((n for n, (x, y) in enumerate(zip(da, db)) if x != y), None)
                size_diffs.append({"function": k, "origin": fa.get("origin"), "bytes": [la, lb],
                                   "first_difference": [list(da[first]) if first is not None and first < len(da) else None,
                                                        list(db[first]) if first is not None and first < len(db) else None]})
                continue
            if ba == bb:
                continue
            diff = [i for i in range(la) if ba[i] != bb[i]]
            expl = {}
            # ADDRESS: absolute RVAs
            for i in diff:
                if i in expl:
                    continue
                for w in range(max(0, i - 3), min(i, la - 4) + 1):
                    va, vb = struct.unpack_from("<I", ba, w)[0], struct.unpack_from("<I", bb, w)[0]
                    if 0x1000 <= va < size_o and 0x1000 <= vb < size_r:
                        sa, sb = so.at(va) or re_.nearest(so, io, va), sr.at(vb) or re_.nearest(sr, ir, vb)
                        if sa and sb and sa == sb:
                            for j in range(w, w + 4):
                                expl.setdefault(j, "ADDRESS")
                            break
            # instruction-level: RIP-relative, immediates
            ins_b = {i.address - rb: i for i in md.disasm(bb, rb)}
            for ia in md.disasm(ba, ra):
                off = ia.address - ra
                ib = ins_b.get(off)
                rng = range(off, off + ia.size)
                pending = [j for j in rng if j in diff and j not in expl]
                if not pending or ib is None or ib.size != ia.size or ia.mnemonic != ib.mnemonic:
                    continue
                x = ia.op_str
                y = ib.op_str
                d_off, d_sz = getattr(ia, "disp_offset", 0), getattr(ia, "disp_size", 0)
                i_off, i_sz = getattr(ia, "imm_offset", 0), getattr(ia, "imm_size", 0)
                ta = tb = None
                if "rip" in x:
                    ta = ia.address + ia.size + ia.disp
                    tb = ib.address + ib.size + ib.disp
                elif (ia.group(capstone.CS_GRP_JUMP) or ia.group(capstone.CS_GRP_CALL)) and x.startswith("0x"):
                    ta, tb = int(x, 16), int(y, 16)
                for j in pending:
                    rel = j - off
                    if ta is not None and ta == 0 and tb == 0 and ((d_sz and d_off <= rel < d_off + d_sz) or (i_sz and i_off <= rel < i_off + i_sz)):
                        expl[j] = "RIPREL"      # both load __ImageBase (RVA 0): the base of an RVA jump table
                    elif ta is not None and ((d_sz and d_off <= rel < d_off + d_sz) or (i_sz and i_off <= rel < i_off + i_sz)):
                        sa, sb = so.at(ta) or re_.nearest(so, io, ta), sr.at(tb) or re_.nearest(sr, ir, tb)
                        if sa and sb and sa == sb:
                            expl[j] = "RIPREL"
                        elif sa and sb and sa[0] == "P" and sb[0] == "P":
                            expl[j] = "DATA_REF"
                    elif i_sz and i_off <= rel < i_off + i_sz:
                        expl[j] = "IMMEDIATE"
            for i in diff:
                expl.setdefault(i, "UNEXPLAINED")
            used = tuple(sorted(set(expl.values())))
            cls = "+".join(used)
            classes[cls] += 1
            by_origin[fa.get("origin", "?")][cls] += 1
            for e in expl.values():
                bytes_by_expl[e] += 1
            if len(examples[cls]) < 8:
                ex = {"function": k[:140], "origin": fa.get("origin"), "differing_bytes": len(diff)}
                if "UNEXPLAINED" in used or "IMMEDIATE" in used:
                    ex["instructions"] = [[f"{ia.mnemonic} {ia.op_str}", f"{ins_b[ia.address - ra].mnemonic} {ins_b[ia.address - ra].op_str}"]
                                          for ia in md.disasm(ba, ra)
                                          if ia.address - ra in ins_b and any(expl.get(j) in ("UNEXPLAINED", "IMMEDIATE") for j in range(ia.address - ra, ia.address - ra + ia.size))][:4]
                examples[cls].append(ex)
    out = {"mapping": a.mapping, "pairs_examined": sum(classes.values()), "classes": dict(classes.most_common()),
           "classes_by_origin": {k: dict(v) for k, v in by_origin.items()}, "differing_bytes_by_explanation": dict(bytes_by_expl),
           "size_differs": size_diffs, "examples": dict(examples)}
    (CONTROLS / "renamed" / "15.3" / ("codediff_%s_vs_%s_%s.json" % (a.orig, a.renm, Path(a.mapping).stem))).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("pairs_examined", "classes", "differing_bytes_by_explanation")}, indent=1))
    for s in size_diffs:
        print("SIZE", s)


if __name__ == "__main__":
    main()
