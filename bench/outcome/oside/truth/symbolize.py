"""TRUTH SIDE. Name every byte of a recorded memory snapshot with PDB symbols and types.

  image .data   -> global variable + field path from the PDB type   (G:_settings_game.station.station_spread)
  pool objects  -> walk each Pool<T>'s `data` vector of item pointers, objects of PDB length (P:Town[22].growth_rate)
  map arrays    -> Tile::base_tiles / Tile::extended_tiles over Map::size tiles          (M:TileBase[1234].m2)
  the rest      -> heap:? (not reachable this way), stack, other modules, image:? (no symbol)

Only the truth side imports this; it reads snapshots the analyst-side watcher wrote.
"""
from __future__ import annotations

import bisect
import json
import re
from pathlib import Path

import numpy as np

BASE_SIZE = re.compile(r"^base(\d+):(\d+)$")


class TypeDB:
    def __init__(self, classes: dict):
        self.c = classes
        self._size = {}

    def size(self, t: str | None):
        if t is None:
            return None
        if t in self._size:
            return self._size[t]
        m = BASE_SIZE.match(t)
        if m:
            s = int(m.group(2))
        elif t.endswith("*") or t.endswith("&"):
            s = 8
        elif t.endswith("]") and "[" in t:
            inner, n = t[: t.rindex("[")], t[t.rindex("[") + 1:-1]
            es = self.size(inner)
            s = es * int(n) if es is not None and n.isdigit() else None
        elif t in self.c:
            s = self.c[t]["length"] or None
        else:
            s = None
        self._size[t] = s
        return s

    def path(self, t: str | None, off: int, depth: int = 0) -> str:
        """Field path of byte `off` inside a value of type t."""
        if depth > 12 or t is None:
            return f"+{off}"
        if t.endswith("]") and "[" in t:
            inner = t[: t.rindex("[")]
            es = self.size(inner)
            if es:
                i, r = divmod(off, es)
                sub = self.path(inner, r, depth + 1)
                return f"[{i}]" + ("" if sub == "" else ("." + sub if not sub.startswith(("[", "+")) else sub))
            return f"+{off}"
        cls = self.c.get(t)
        if not cls:
            return "" if off == 0 else f"+{off}"
        best = None
        for fo, fn, ft, bp in cls["fields"]:
            if fo <= off:
                fs = self.size(ft)
                if fs is None or off < fo + fs or best is None or fo >= best[0]:
                    if best is None or fo > best[0] or (fo == best[0] and (fs or 0) > (best[3] or 0)):
                        best = (fo, fn, ft, fs)
        for bo, bt in cls["bases"]:
            bs = self.size(bt)
            if bo <= off and bs and off < bo + bs and (best is None or bo >= best[0]):
                sub = self.path(bt, off - bo, depth + 1)
                return sub
        if best is None:
            return f"+{off}"
        fo, fn, ft, fs = best
        if fs is not None and off >= fo + fs:
            return f"{fn}+{off - fo}(pad)"
        sub = self.path(ft, off - fo, depth + 1)
        if sub == "":
            return fn
        return fn + (sub if sub.startswith(("[", "+")) else "." + sub)


class Truth:
    def __init__(self, truth_dir: Path):
        d = json.loads((Path(truth_dir) / "pdbinfo_dia.json").read_text())
        self.types = TypeDB(d["classes"])
        gl = [g for g in d["globals"]]
        gl.sort(key=lambda g: g["rva"])
        self.g = gl
        self.g_starts = [g["rva"] for g in gl]
        self.g_size = []
        for i, g in enumerate(gl):
            s = self.types.size(g["type"])
            nxt = gl[i + 1]["rva"] - g["rva"] if i + 1 < len(gl) else 64
            self.g_size.append(s if s else nxt)
        self.by_name = {}
        for g in gl:
            self.by_name.setdefault(g["name"], g)
        self.pools = [g for g in gl if g["type"] and g["type"].startswith("Pool<")]

    # ---- image
    def global_at(self, rva: int):
        i = bisect.bisect_right(self.g_starts, rva) - 1
        if i < 0:
            return None
        g = self.g[i]
        if rva < g["rva"] + self.g_size[i]:
            return g
        return None

    def name_rva(self, rva: int):
        g = self.global_at(rva)
        if g is None:
            return {"kind": "image_nosym", "name": f"image:?+{rva:#x}"}
        p = self.types.path(g["type"], rva - g["rva"])
        name = g["name"] + ("" if p == "" else (p if p.startswith(("[", "+")) else "." + p))
        return {"kind": classify_global(g["name"]), "name": "G:" + name, "global": g["name"]}

    # ---- snapshot memory
    @staticmethod
    def view(meta: dict, arrays: dict):
        return MemView(meta, arrays)

    def heap_objects(self, mv: "MemView"):
        """Intervals (start, end, label, type) of pool items and map arrays in this snapshot."""
        objs = []
        ib = mv.image_base
        for p in self.pools:
            cls = self.types.c.get(p["type"])
            if not cls:
                continue
            fdata = [f for f in cls["fields"] if f[1] == "data"]
            if not fdata:
                continue
            vec = ib + p["rva"] + fdata[0][0]
            first, last = mv.q(vec), mv.q(vec + 8)
            if not first or not last or last < first or last - first > 8 * 2_000_000:
                continue
            elem_t = fdata[0][2].split("std::vector<", 1)[1].split(" *", 1)[0]
            esz = self.types.size(elem_t) or 0
            ptrs = mv.qs(first, (last - first) // 8)
            short = p["name"].lstrip("_").replace("_pool", "")
            for i, a in enumerate(ptrs):
                if a:
                    objs.append((int(a), int(a) + esz, f"P:{elem_t}[{i}]", elem_t, short))
        size = mv.u32(ib + self.by_name["Map::size"]["rva"])
        for gname, t in (("Tile::base_tiles", "Tile::TileBase"), ("Tile::extended_tiles", "Tile::TileExtended")):
            g = self.by_name.get(gname)
            if g and size:
                a = mv.q(ib + g["rva"])
                es = self.types.size(t)
                if a and es:
                    objs.append((a, a + es * size, f"M:{t.split('::')[1]}", f"{t}[{size}]", "map"))
        objs.sort()
        return objs

    def namer(self, mv: "MemView"):
        objs = self.heap_objects(mv)
        starts = [o[0] for o in objs]

        def name(addr: int):
            reg = mv.region_of(addr)
            if reg is None:
                return {"kind": "unmapped", "name": f"?{addr:#x}"}
            if reg["cls"] == "image":
                if reg["module"] == "target.exe":
                    return self.name_rva(addr - mv.image_base)
                return {"kind": "other_module", "name": f"mod:{reg['module']}"}
            if reg["cls"] == "stack":
                return {"kind": "stack", "name": "stack"}
            i = bisect.bisect_right(starts, addr) - 1
            if i >= 0 and addr < objs[i][1]:
                s, e, label, t, pool = objs[i]
                if label.startswith("M:"):
                    es = self.types.size(t.split("[")[0])
                    idx, r = divmod(addr - s, es)
                    p = self.types.path(t.split("[")[0], r)
                    return {"kind": "map", "name": f"{label}[{idx}].{p}", "object": f"{label}[{idx}]", "field": p}
                p = self.types.path(t, addr - s)
                return {"kind": "pool_object", "name": f"{label}.{p}", "object": label, "field": p, "pool": pool}
            return {"kind": "heap_unresolved", "name": f"heap:?{addr & ~7:#x}"}
        return name


def classify_global(name: str) -> str:
    if name.startswith(("_settings_game", "_settings_newgame", "_settings_client", "_old_", "_settings_")):
        return "setting"
    return "global"


class MemView:
    def __init__(self, meta, arrays):
        self.regions = sorted(meta["regions"], key=lambda r: r["base"])
        self.starts = [r["base"] for r in self.regions]
        self.arr = {b: a.view(np.uint8) for b, a in arrays.items()}
        ib = [r["module_base"] for r in self.regions if r.get("module") == "target.exe"]
        self.image_base = ib[0] if ib else None

    def region_of(self, addr):
        i = bisect.bisect_right(self.starts, addr) - 1
        if i >= 0 and addr < self.regions[i]["base"] + self.regions[i]["size"]:
            return self.regions[i]
        return None

    def bytes(self, addr, n):
        r = self.region_of(addr)
        if r is None or r["base"] not in self.arr or addr + n > r["base"] + r["size"]:
            return None
        o = addr - r["base"]
        return self.arr[r["base"]][o:o + n]

    def q(self, addr):
        b = self.bytes(addr, 8)
        return int(b.view(np.uint64)[0]) if b is not None else None

    def u32(self, addr):
        b = self.bytes(addr, 4)
        return int(b.view(np.uint32)[0]) if b is not None else None

    def qs(self, addr, n):
        b = self.bytes(addr, 8 * n)
        return b.view(np.uint64) if b is not None else np.zeros(0, np.uint64)


def changed_bytes(mv_a: MemView, mv_b: MemView):
    """Absolute addresses whose byte differs between two snapshots of the same process."""
    out = []
    for base, a in mv_a.arr.items():
        b = mv_b.arr.get(base)
        if b is None or b.shape != a.shape:
            continue
        idx = np.flatnonzero(a != b)
        if idx.size:
            out.append(base + idx.astype(np.int64))
    return np.concatenate(out) if out else np.zeros(0, np.int64)


def symbolized_diff(truth: Truth, mv_a: MemView, mv_b: MemView):
    """{element name: {kind, bytes, ...}} for every byte that changed between a and b."""
    name_a, name_b = truth.namer(mv_a), truth.namer(mv_b)
    out = {}
    for addr in changed_bytes(mv_a, mv_b):
        n = name_b(int(addr))
        if n["kind"] == "heap_unresolved":
            na = name_a(int(addr))
            if na["kind"] != "heap_unresolved":
                n = dict(na, note="object gone after")
        e = out.setdefault(n["name"], dict(n, bytes=0, addrs=[]))
        e["bytes"] += 1
        e["addrs"].append(int(addr))
    return out
