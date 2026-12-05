"""Planted one-site faults for the PE checker (2026-12-02 night, CHECKER_04.md section 4). Analysis tool, not a checker
version: it imports a checker module (checker_pe_v03 or checker_pe_v04) unchanged and patches side B's code in angr's
loader memory right after B is loaded, before anything is lifted. No binary file is written.

    python mutants_pe.py gen <pairs.jsonl> <records dir> <out.jsonl> [--seed S] [--per-bin N]
    python mutants_pe.py run <mutants.jsonl> <checker module> <out dir>          (loops 'one' in subprocesses)
    python mutants_pe.py one <checker module> <spec.json> <mutant.json> <out.json>

gen: pairs whose record is PROVED or BOUNDED and whose matcher code class is 'exact' (the two functions are the same
code, so the planted fault is the only difference), stratified by size bin (--per-bin per bin, seeded). For each pair
B's function is walked from its entry (direct jumps, conditional exits, call fall-throughs; at most 64 blocks inside
entry..entry+16 KB) and one site is drawn per operator (seed | pair | operator):
  jcc      flip a conditional branch (opcode low bit: je<->jne, jl<->jge, ...)
  imm      an immediate operand +1 (-1 if +1 does not fit its encoding); not on rsp/rbp, not branches
  alu      add <-> sub (01/29, 03/2B, 05/2D, 81|83 /0 <-> /5); not on rsp
  disp_r   a rip-relative operand into a read-only section: displacement +8   (layout operand: another address)
  disp_w   a rip-relative operand into a writable section: displacement +8
  disp_x   a rip-relative operand into an executable section: displacement +8
plus one control per pair (op 'none': no patch).
"""
import hashlib
import json
import os
import random
import subprocess
import sys

OPS = ["jcc", "imm", "alu", "disp_r", "disp_w", "disp_x"]
BINS = ["<10", "10-39", "40-149", ">=150"]


def walk(p, entry, max_blocks=64, span=0x4000):
    seen, todo, insns = set(), [entry], []
    while todo and len(seen) < max_blocks:
        a = todo.pop()
        if a in seen or not (entry <= a < entry + span):
            continue
        seen.add(a)
        try:
            b = p.factory.block(a)
        except Exception:  # noqa
            continue
        if not b.size:
            continue
        insns.extend(b.capstone.insns)
        jk = b.vex.jumpkind
        if jk == "Ijk_Call":
            todo.append(a + b.size)
        elif jk == "Ijk_Boring":
            todo.extend(t for t in b.vex.constant_jump_targets)
    return sorted({i.address: i for i in insns}.values(), key=lambda i: i.address)


def _sec(p, v):
    for s in p.loader.main_object.sections:
        if s.vaddr <= v < s.vaddr + s.memsize:
            return s
    return None


def _prefix_len(bs):
    i = 0
    while i < len(bs) and (bs[i] in (0x66, 0x67, 0xF2, 0xF3, 0x2E, 0x3E) or 0x40 <= bs[i] <= 0x4F):
        i += 1
    return i


def sites(p, insns):
    from capstone import x86 as X
    out = {k: [] for k in OPS}
    for ci in insns:
        i = ci.insn if hasattr(ci, "insn") else ci
        bs = bytes(i.bytes)
        mn = i.mnemonic
        regs = " ".join(i.op_str.split())
        if mn.startswith("j") and mn != "jmp" and mn not in ("jrcxz", "jecxz"):
            if 0x70 <= bs[0] <= 0x7F:
                out["jcc"].append((i.address, bs[:1], bytes([bs[0] ^ 1]), f"{mn} {i.op_str}"))
            elif bs[0] == 0x0F and 0x80 <= bs[1] <= 0x8F:
                out["jcc"].append((i.address + 1, bs[1:2], bytes([bs[1] ^ 1]), f"{mn} {i.op_str}"))
            continue
        if mn.startswith(("call", "jmp", "ret", "push", "pop", "int")):
            continue
        ops = list(i.operands)
        rip = [o for o in ops if o.type == X.X86_OP_MEM and o.mem.base == X.X86_REG_RIP]
        if rip:
            d = rip[0].mem.disp
            tgt = i.address + i.size + d
            s = _sec(p, tgt)
            if s is not None:
                kind = "disp_x" if s.is_executable else ("disp_w" if s.is_writable else "disp_r")
                db = (d & 0xFFFFFFFF).to_bytes(4, "little")
                k = bs.find(db)
                if k >= 0 and bs.find(db, k + 1) < 0:
                    nb = ((d + 8) & 0xFFFFFFFF).to_bytes(4, "little")
                    out[kind].append((i.address + k, db, nb, f"{mn} {i.op_str} -> {s.name.strip(chr(0))}+8"))
        if "rsp" in regs or "rbp" in regs or rip:
            continue
        imms = [o for o in ops if o.type == X.X86_OP_IMM]
        if imms:
            v = imms[0].imm
            for size in (1, 2, 4):
                raw = bs[-size:]
                if int.from_bytes(raw, "little", signed=True) == v or int.from_bytes(raw, "little") == (v & ((1 << (8 * size)) - 1)):
                    lo, hi = -(1 << (8 * size - 1)), (1 << (8 * size)) - 1
                    nv = v + 1 if v + 1 <= hi else v - 1
                    if lo <= nv <= hi:
                        out["imm"].append((i.address + i.size - size, raw, (nv & ((1 << (8 * size)) - 1)).to_bytes(size, "little"),
                                           f"{mn} {i.op_str} imm{8 * size} {v}->{nv}"))
                    break
        pl = _prefix_len(bs)
        if pl < len(bs):
            op = bs[pl]
            swap = {0x01: 0x29, 0x29: 0x01, 0x03: 0x2B, 0x2B: 0x03, 0x05: 0x2D, 0x2D: 0x05}
            if op in swap and mn in ("add", "sub"):
                out["alu"].append((i.address + pl, bytes([op]), bytes([swap[op]]), f"{mn} {i.op_str}"))
            elif op in (0x81, 0x83) and pl + 1 < len(bs) and mn in ("add", "sub"):
                m = bs[pl + 1]
                r = (m >> 3) & 7
                if r in (0, 5):
                    nm = (m & 0xC7) | ((5 if r == 0 else 0) << 3)
                    out["alu"].append((i.address + pl + 1, bytes([m]), bytes([nm]), f"{mn} {i.op_str}"))
    return out


def gen(pairs, recdir, outp, seed="mut04", per_bin=10):
    import angr
    recs = {}
    for f in os.listdir(recdir):
        r = json.load(open(os.path.join(recdir, f)))
        recs[r["pair_id"]] = r
    specs = [json.loads(l) for l in open(pairs)]
    elig = [s for s in specs if recs.get(s["pair_id"], {}).get("verdict") in ("PROVED", "BOUNDED")
            and s["route_info"]["code"] == "exact"]
    rng = random.Random(seed)
    chosen = []
    for b in BINS:
        pool = sorted([s for s in elig if s["route_info"]["size_bin"] == b], key=lambda s: s["pair_id"])
        rng.shuffle(pool)
        chosen += pool[:per_bin]
    projs = {}
    n = 0
    with open(outp, "w", newline="\n") as fo:
        for s in chosen:
            binb = s["sides"]["B"]["binary"]
            if binb not in projs:
                projs[binb] = angr.Project(binb, auto_load_libs=False)
            p = projs[binb]
            st = sites(p, walk(p, s["sides"]["B"]["addr"]))
            base = {"pair_id": s["pair_id"], "v03": recs[s["pair_id"]]["verdict"], "size_bin": s["route_info"]["size_bin"]}
            fo.write(json.dumps(dict(base, mid=hashlib.sha1((s["pair_id"] + "|none").encode()).hexdigest()[:16],
                                     op="none")) + "\n")
            for op in OPS:
                cands = st[op]
                if not cands:
                    continue
                a, old, new, txt = random.Random(f"{seed}|{s['pair_id']}|{op}").choice(cands)
                if b"\xcd\x29" in new:
                    continue
                fo.write(json.dumps(dict(base, mid=hashlib.sha1((s["pair_id"] + "|" + op).encode()).hexdigest()[:16],
                                         op=op, addr=a, old=old.hex(), new=new.hex(), insn=txt,
                                         n_sites=len(cands))) + "\n")
                n += 1
    print(len(chosen), "pairs,", n, "mutants")


def one(modname, specf, mutf, outf):
    mut = json.load(open(mutf))
    mod = __import__(modname)
    PE = mod.PE
    cls = mod.PESide04 if hasattr(mod, "PESide04") else PE.PESide
    orig = cls.load

    def patched(self):
        orig(self)
        if self.name == "B" and mut["op"] != "none":
            mem = self.p.loader.memory
            old, new = bytes.fromhex(mut["old"]), bytes.fromhex(mut["new"])
            have = mem.load(mut["addr"], len(old))
            if have != old:
                raise RuntimeError(f"mutant site mismatch at {mut['addr']:#x}: {have.hex()} != {old.hex()}")
            mem.store(mut["addr"], new)

    cls.load = patched
    spec = json.load(open(specf))
    spec["pair_id"] = spec["pair_id"] + "|mut:" + mut["op"]
    json.dump(spec, open(outf + ".spec", "w"))
    sys.argv = [modname, outf + ".spec", outf]
    mod.main()
    os.unlink(outf + ".spec")
    rec = json.load(open(outf))
    rec["mutant"] = mut
    json.dump(rec, open(outf, "w"), indent=1, default=str)


def run(mutp, modname, outdir, pairs):
    os.makedirs(outdir, exist_ok=True)
    specs = {json.loads(l)["pair_id"]: json.loads(l) for l in open(pairs)}
    for l in open(mutp):
        m = json.loads(l)
        outf = os.path.join(outdir, m["mid"] + ".json")
        if os.path.exists(outf):
            continue
        sp = os.path.join(outdir, m["mid"] + ".pair.json")
        spec = dict(specs[m["pair_id"]])
        if os.environ.get("MUT_MEM"):      # memory budget for 2 GB containers (recorded in each record's budget)
            spec["budget"] = dict(spec["budget"], mem_mb=int(os.environ["MUT_MEM"]))
        json.dump(spec, open(sp, "w"))
        mf = os.path.join(outdir, m["mid"] + ".mut.json")
        json.dump(m, open(mf, "w"))
        try:
            r = subprocess.run([sys.executable, __file__, "one", modname, sp, mf, outf], capture_output=True, text=True,
                               timeout=specs[m["pair_id"]]["budget"]["time_s"] + 20)
            if not os.path.exists(outf):
                json.dump({"pair_id": m["pair_id"], "verdict": "GAVE_UP", "mutant": m,
                           "reason": f"checker-crash rc={r.returncode}: {r.stderr[-400:]}"}, open(outf, "w"), indent=1)
        except subprocess.TimeoutExpired:
            json.dump({"pair_id": m["pair_id"], "verdict": "GAVE_UP", "reason": "budget:hard-kill", "mutant": m},
                      open(outf, "w"), indent=1)
        for f in (sp, mf):
            os.unlink(f)
        print(m["mid"], m["op"], json.load(open(outf))["verdict"], flush=True)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "gen":
        a = sys.argv[2:]
        seed = a[a.index("--seed") + 1] if "--seed" in a else "mut04"
        pb = int(a[a.index("--per-bin") + 1]) if "--per-bin" in a else 10
        gen(a[0], a[1], a[2], seed, pb)
    elif cmd == "one":
        one(*sys.argv[2:6])
    elif cmd == "run":
        run(*sys.argv[2:6])
