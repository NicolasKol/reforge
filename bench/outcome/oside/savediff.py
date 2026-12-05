"""Instrument 2, part 2: which parts of two saves differ, named by the save's own field names.

A difference is reported at the finest level the file describes:
  table chunk   (chunk, element index, field path)   e.g. ("CITY", 22, "growth_rate")
  raw element   (chunk, element index, byte offset)
  RIFF blob     (chunk, byte offset); for blobs whose length is a multiple of the tile count
                (map size from the MAPS chunk's dim_x * dim_y) also tile index and byte in tile
"""
from __future__ import annotations

from . import savefmt


def _flatten(v, path=""):
    if isinstance(v, dict):
        for k, x in v.items():
            yield from _flatten(x, f"{path}.{k}" if path else k)
    elif isinstance(v, list):
        for j, x in enumerate(v):
            yield from _flatten(x, f"{path}[{j}]")
    else:
        yield path, v


def tile_count(save) -> int | None:
    ch = save["chunks"].get("MAPS")
    if ch and ch.elements:
        e = next(iter(ch.elements.values()))
        if isinstance(e, dict) and "dim_x" in e and "dim_y" in e:
            return e["dim_x"] * e["dim_y"]
    return None


def diff(a, b, max_raw_bytes: int = 20000):
    """Return a list of dicts: {chunk, index, field|byte|tile, old, new, kind}."""
    out = []
    tiles = tile_count(b) or tile_count(a)
    for tag in sorted(set(a["chunks"]) | set(b["chunks"])):
        ca, cb = a["chunks"].get(tag), b["chunks"].get(tag)
        if ca is None or cb is None:
            out.append({"chunk": tag, "kind": "chunk_added" if ca is None else "chunk_removed"})
            continue
        if ca.riff is not None or cb.riff is not None:
            ra, rb = ca.riff or b"", cb.riff or b""
            if ra == rb:
                continue
            if len(ra) != len(rb):
                out.append({"chunk": tag, "kind": "riff_length", "old": len(ra), "new": len(rb)})
            per_tile = (len(rb) // tiles) if tiles and len(rb) % tiles == 0 else None
            n = 0
            for j in range(min(len(ra), len(rb))):
                if ra[j] != rb[j]:
                    rec = {"chunk": tag, "kind": "riff_byte", "byte": j, "old": ra[j], "new": rb[j]}
                    if per_tile:
                        rec["tile"], rec["tile_byte"] = divmod(j, per_tile)
                    out.append(rec)
                    n += 1
                    if n >= max_raw_bytes:
                        out.append({"chunk": tag, "kind": "truncated"})
                        break
            continue
        for idx in sorted(set(ca.elements) | set(cb.elements)):
            ea, eb = ca.elements.get(idx), cb.elements.get(idx)
            if ea == eb:
                continue
            if ea is None or eb is None:
                out.append({"chunk": tag, "index": idx, "kind": "element_added" if ea is None else "element_removed"})
                continue
            if isinstance(ea, dict) and isinstance(eb, dict):
                fa, fb = dict(_flatten(ea)), dict(_flatten(eb))
                for k in sorted(set(fa) | set(fb)):
                    if fa.get(k) != fb.get(k):
                        va, vb = fa.get(k), fb.get(k)
                        if isinstance(va, bytes) or isinstance(vb, bytes):
                            va, vb = (va or b"").hex(), (vb or b"").hex()
                        out.append({"chunk": tag, "index": idx, "kind": "field", "field": k, "old": va, "new": vb})
            else:
                ba = ea if isinstance(ea, bytes) else b""
                bb = eb if isinstance(eb, bytes) else b""
                for j in range(max(len(ba), len(bb))):
                    x = ba[j] if j < len(ba) else None
                    y = bb[j] if j < len(bb) else None
                    if x != y:
                        out.append({"chunk": tag, "index": idx, "kind": "raw_byte", "byte": j, "old": x, "new": y})
    return out


def coverage(save) -> dict:
    """How much of the file the parser understood by structure."""
    chunks = save["chunks"].values()
    return {"chunks": len(save["chunks"]),
            "table_chunks": sum(1 for c in chunks if c.header is not None),
            "riff_chunks": sum(1 for c in chunks if c.riff is not None),
            "headerless_array_chunks": sum(1 for c in chunks if c.header is None and c.riff is None),
            "elements": sum(len(c.elements) for c in chunks),
            "elements_raw_or_tail": sum(c.raw_elements for c in chunks),
            "problems": save["problems"], "trailing_bytes": save["trailing_bytes"]}
