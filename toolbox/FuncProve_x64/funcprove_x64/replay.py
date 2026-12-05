"""Native cross-checks (no angr): replay REFUTED witnesses and fuzz PROVED/BOUNDED pairs.

Both functions are executed on the real CPU inside their real binaries with the real libc, via the
LD_PRELOAD harness in native/. Observables compared: status (ok / fault <sig> / timeout / exit <code>
/ abort), the return value masked to the declared type, all bytes of every parameter region, every
matched global, and the captured stdout. Heap contents and pointers into the C library or heap are not
comparable natively (recorded as 'opaque'). Pointer fields (from DWARF types) in globals and parameter
regions are compared by the symbol they point into, since raw addresses differ between binaries.
"""
import hashlib
import json
import os
import random
import struct
import subprocess
import tempfile
from pathlib import Path

from funcprove_x64 import abi

HERE = Path(__file__).resolve().parent
SO_CACHE = Path(os.environ.get("PROOF_NATIVE_DIR", "/tmp/proof_native"))
REGION_SIZE = 0x1000


def harness():
    src = [HERE / "native" / "replay.c", HERE / "native" / "call.S"]
    h = hashlib.sha256(b"".join(p.read_bytes() for p in src)).hexdigest()[:12]
    so = SO_CACHE / f"replay-{h}.so"
    if not so.exists():
        SO_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = so.with_suffix(".tmp%d" % os.getpid())
        subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", str(tmp)] + [str(p) for p in src], check=True)
        os.replace(tmp, so)
    return so


def _ext(v, w, signed):
    v &= (1 << w) - 1
    if signed and v >> (w - 1):
        v -= 1 << w
    v &= (1 << 64) - 1
    if w < 32:
        v &= 0xFFFFFFFF
    return v


def build_job(rec, spec, side, values, timeout=3):
    """values: input name -> int (same encoding as the checker's symbols)."""
    sd = spec["sides"][side]
    lines = [f"fn {sd['addr']:x}", f"timeout {timeout}"]
    for loc, nm, w, signed in rec["abi"]:
        if nm.startswith("region:"):
            continue
        if loc.startswith("xmm"):
            lines.append(f"xmm {loc[3:]} {values.get(nm, 0) & ((1 << w) - 1):x}")
        else:
            lines.append(f"reg {loc} {_ext(values.get(nm, 0), w, signed):x}")
    for loc, nm, w, signed in rec["abi"]:
        if nm.startswith("region:"):
            pass
    for rname, addr, size in rec["regions"]:
        lines.append(f"map {addr:x} {size}")
        v = values.get(f"in:{rname}", 0)
        lines.append(f"mem {addr:x} {v.to_bytes(size, 'big').hex()}")
        lines.append(f"dump {addr:x} {size}")
        for loc, nm, w, signed in rec["abi"]:
            if nm == f"region:{rname}":
                lines.append(f"reg {loc} {addr:x}")
    for g in sd["globals"]:
        a = g["addr"][side]
        if g["symbolic"]:
            v = values.get(f"g:{g['name']}", 0)
            lines.append(f"mem {a:x} {v.to_bytes(g['size'], 'big').hex()}")
        lines.append(f"dump {a:x} {g['size']}")
    ret = spec["proto"]["ret"]
    if ret["k"] == "ptr" and ret["to"]["k"] == "base" and ret["to"].get("size") == 1:
        lines.append("retstr 1")
    return "\n".join(lines) + "\n"


def run_native(binary, job, so):
    with tempfile.TemporaryDirectory() as td:
        jin, jout, jso = Path(td, "in"), Path(td, "out"), Path(td, "stdout")
        jin.write_text(job)
        env = {"PATH": "/usr/bin:/bin", "LD_PRELOAD": str(so), "REPLAY_IN": str(jin), "REPLAY_OUT": str(jout),
               "REPLAY_STDOUT": str(jso)}
        try:
            r = subprocess.run([binary], env=env, capture_output=True, timeout=20)
            rc = r.returncode
        except subprocess.TimeoutExpired:
            return {"status": "harness-timeout"}
        res = {"rc": rc, "dumps": {}}
        if not jout.exists():
            return {"status": f"harness-failed rc={rc}"}
        for ln in jout.read_text().splitlines():
            parts = ln.split(" ", 2)
            if parts[0] == "status":
                res["status"] = " ".join(parts[1:])
            elif parts[0] in ("rax", "rdx", "xmm0", "xmm1"):
                res[parts[0]] = int(parts[1], 16)
            elif parts[0] == "dump":
                res["dumps"][int(parts[1], 16)] = bytes.fromhex(parts[2]) if len(parts) > 2 else b""
            elif parts[0] == "retstr":
                res["retstr"] = bytes.fromhex(parts[1]) if len(parts) > 1 else b""
        res["stdout"] = jso.read_bytes() if jso.exists() else b""
        if "status" not in res:   # killed or crashed before reporting: a harness failure, not an observation
            res["status"] = f"harness-incomplete rc={rc}"
        return res


def _member_mask(t):
    return sorted(abi.member_mask(t))


def observe(rec, spec, side, res):
    """Reduce a native result to comparable observables."""
    sd = spec["sides"][side]
    obs = {"status": res.get("status")}
    if res.get("status") != "ok":
        if res.get("status", "").startswith("exit"):
            pass
        else:
            obs["stdout"] = res.get("stdout", b"").hex()
            return obs
    ret = spec["proto"]["ret"]
    k = ret["k"]
    if res.get("status") == "ok" and k != "void":
        if abi.is_float(ret):
            obs["ret"] = hex(res["xmm0"] & ((1 << (ret["size"] * 8)) - 1))
        elif k in ("struct", "union"):
            cl = abi.struct_classes(ret)
            mask = _member_mask(ret)
            if cl is None:
                raw = res["dumps"][abi.RET_REGION]
            else:
                raw = res["rax"].to_bytes(8, "little") + res["rdx"].to_bytes(8, "little")
            obs["ret"] = bytes(raw[o] for o in mask).hex()
        elif k == "ptr":
            if "retstr" in res:
                obs["ret"] = ("str", res["retstr"].hex())
            else:
                a = res["rax"]
                tag = ("opaque",)
                for rname, base, size in rec["regions"]:
                    if base <= a < base + size:
                        tag = ("region", rname, a - base)
                for o in sd.get("objects", []):
                    if o["addr"] <= a < o["addr"] + max(o["size"], 1):
                        tag = ("obj", o["name"].split(".")[0], a - o["addr"])
                if a == 0:
                    tag = ("null",)
                obs["ret"] = tag
        else:
            w, _ = abi.int_width(ret)
            obs["ret"] = hex(res["rax"] & ((1 << w) - 1))
    syms = [(o["name"], o["addr"], o["size"]) for o in sd.get("objects", [])] +            [(f["name"], f["addr"], f["size"]) for f in sd.get("functions", [])]
    params = spec["proto"]["params"]
    for rname, base, size in rec["regions"]:
        if rname == "ret":
            continue
        raw = res["dumps"].get(base, b"")
        i = int(rname[1:])
        po = abi.region_ptr_offsets(params[i]["t"]["to"]) if params[i]["t"]["k"] == "ptr" else set()
        obs[f"region:{rname}"] = _with_ptrs(raw, po, syms, abi.readonly_reader(sd["binary"]), _mapped(rec))
    for g in sd["globals"]:
        raw = res["dumps"].get(g["addr"][side], b"")
        if g["symbolic"]:
            obs[f"global:{g['name']}"] = raw.hex()
        elif g.get("ptr_offsets"):
            # pointer fields are compared by the symbol they point into, other bytes raw
            obs[f"global:{g['name']}"] = _with_ptrs(raw, set(g["ptr_offsets"]), syms, abi.readonly_reader(sd["binary"]), _mapped(rec))
    obs["stdout"] = res.get("stdout", b"").hex()
    return obs


def _mapped(rec):
    """The parameter regions actually mapped for this pair: (name, base, size)."""
    return [tuple(x) for x in rec.get("regions") or []]


def _with_ptrs(raw, ptr_offs, syms, ro=None, regions=()):
    if not ptr_offs:
        return raw.hex()
    parts, i = [], 0
    for p in sorted(ptr_offs):
        if p + 8 > len(raw) or p < i:
            continue
        parts.append(raw[i:p].hex())
        v = int.from_bytes(raw[p:p + 8], "little")
        if not v:
            parts.append("null")
        else:
            n = abi.normalise_ptr(v, syms, ro)
            if n[0] == "raw":
                # parameter regions sit at fixed addresses; anything else (heap, libc, stack) differs
                # between processes and is not comparable natively
                # (only regions mapped for this pair: glibc's heap can lie in the same address window)
                n = next((("param", nm, v - base) for nm, base, size in regions if base <= v < base + size), "opaque")
            parts.append(str(n))
        i = p + 8
    parts.append(raw[i:].hex())
    return "|".join(parts)


def diff_obs(oa, ob):
    keys = sorted(set(oa) | set(ob))
    d = [k for k in keys if oa.get(k) != ob.get(k)]
    if oa.get("ret") == ("opaque",) or ob.get("ret") == ("opaque",):
        d = [k for k in d if k != "ret"]
    return d


def values_from_witness(rec):
    return {n: int(v, 16) for n, v in rec["witness"]["inputs"].items()}


def replay_witness(spec, rec, so=None):
    so = so or harness()
    vals = values_from_witness(rec)
    out = {}
    for side in ("A", "B"):
        job = build_job(rec, spec, side, vals)
        res = run_native(spec["sides"][side]["binary"], job, so)
        out[side] = observe(rec, spec, side, res)
    d = diff_obs(out["A"], out["B"])
    undetermined = any(o["status"] in ("timeout", "harness-timeout") or str(o["status"]).startswith("harness")
                       for o in out.values())
    return {"confirmed": bool(d) and not undetermined, "differs_in": d, "undetermined": undetermined,
            "native": {s: {k: (v if len(str(v)) < 200 else str(v)[:200] + "...") for k, v in o.items()} for s, o in out.items()}}


# ------------------------------------------------------------------ random inputs
def _rand_int(rng, w, signed):
    r = rng.random()
    if r < 0.15:
        v = rng.choice([0, 1, -1, 2, -2])
    elif r < 0.25:
        v = rng.choice([(1 << (w - 1)) - 1, -(1 << (w - 1)), (1 << w) - 1])
    elif r < 0.75:
        v = rng.randint(-20, 20)
    else:
        v = rng.getrandbits(w)
    return v & ((1 << w) - 1)


def _fill(rng, t, size):
    """Bytes for a region whose pointee type is t."""
    k = t["k"]
    buf = bytearray(size)
    if k == "base" and t["size"] == 1:
        n = rng.choice([0, 1, 2, 3, 5, 8, 16, rng.randint(0, 60)])
        alphabet = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123456789 ,.;:+-*/()=_#\t\n"
        for i in range(n):
            buf[i] = rng.choice(alphabet) if rng.random() < 0.9 else rng.randint(1, 255)
        buf[n] = 0
        return bytes(buf)
    if abi.is_float(t):
        sz = t["size"]
        for i in range(0, size - sz + 1, sz):
            r = rng.random()
            x = rng.choice([0.0, 1.0, -1.0, 0.5]) if r < 0.2 else rng.uniform(-100, 100)
            buf[i:i + sz] = struct.pack("<d" if sz == 8 else "<f", x)
        return bytes(buf)
    el = abi.type_size(t) if k in ("base", "enum") else 4
    el = el if el in (1, 2, 4, 8) else 4
    for i in range(0, size - el + 1, el):
        v = rng.randint(-50, 50) if rng.random() < 0.85 else rng.getrandbits(el * 8)
        buf[i:i + el] = (v & ((1 << (el * 8)) - 1)).to_bytes(el, "little")
    return bytes(buf)


def random_values(rec, spec, rng):
    vals = {}
    params = spec["proto"]["params"]
    for nm, d in rec["inputs"].items():
        bits, kind = d["bits"], d["kind"]
        if kind == "int":
            vals[nm] = _rand_int(rng, bits, d["extra"])
        elif kind == "float":
            x = rng.choice([0.0, 1.0, -1.0, 0.5, 2.0]) if rng.random() < 0.3 else rng.uniform(-1000, 1000)
            vals[nm] = struct.unpack("<Q", struct.pack("<d", x))[0] if bits == 64 else struct.unpack("<I", struct.pack("<f", x))[0]
        elif kind == "region":
            if nm == "in:ret":
                vals[nm] = 0
                continue
            i = int(nm[len("in:p"):])
            to = params[i]["t"]["to"]
            vals[nm] = int.from_bytes(_fill(rng, to, bits // 8), "big")
        elif kind == "global":
            n = bits // 8
            b = bytearray(n)
            for j in range(0, n, 4):
                v = rng.randint(-10, 10)
                b[j:j + 4] = (v & 0xFFFFFFFF).to_bytes(4, "little")[: n - j]
            vals[nm] = int.from_bytes(bytes(b), "big")
        else:
            vals[nm] = 0
    return vals


def fuzz(spec, rec, n=100, seed=0, so=None):
    so = so or harness()
    rng = random.Random(f"{seed}|{rec['pair_id']}")
    stats = {"runs": 0, "equal": 0, "differ": 0, "undetermined": 0, "examples": []}
    for _ in range(n):
        vals = random_values(rec, spec, rng)
        out = {}
        for side in ("A", "B"):
            res = run_native(spec["sides"][side]["binary"], build_job(rec, spec, side, vals), so)
            out[side] = observe(rec, spec, side, res)
        stats["runs"] += 1
        if any(o["status"] in ("timeout", "harness-timeout") or str(o["status"]).startswith("harness") for o in out.values()):
            stats["undetermined"] += 1
            continue
        d = diff_obs(out["A"], out["B"])
        if d:
            stats["differ"] += 1
            if len(stats["examples"]) < 3:
                stats["examples"].append({"differs_in": d, "inputs": {k: hex(v) if v < (1 << 128) else hex(v)[:80] + "..."
                                                                       for k, v in vals.items()},
                                          "status": [out["A"]["status"], out["B"]["status"]],
                                          "ret": [out["A"].get("ret"), out["B"].get("ret")],
                                          "inputs_full": {k: hex(v) for k, v in vals.items()}})
        else:
            stats["equal"] += 1
    return stats
