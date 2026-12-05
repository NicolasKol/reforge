"""
crosscheck.py - independent checks of the PDB oracle, run before anything is graded against it.

Who calls it: run_slice.py (stage "crosscheck") per build cell, or a person:
    python oracle_pdb/crosscheck.py <cell dir> --layout-dir <out>/layout/<program>
Reads:  <cell>/truth/oracle_functions.json, oracle_vtables.json, oracle_classes.json, oracle_publics.json
        <cell>/<program>.exe          exception directory, code bytes          (check A)
        <cell>/<program>.map          the linker's map file                    (check B)
        <layout dir>/*.layout.txt     the compiler's class layout report       (check C)
Writes: <cell>/truth/crosscheck.json   counts, every disagreement with an explanation category, and
                                       the disagreements no rule explains under "unexplained"

An explanation category is assigned by a rule that looks at recorded evidence (a flag, a byte, a
name); a disagreement that no rule covers stays UNEXPLAINED and is listed.  The oracle's side of
every comparison is the oracle's written output; the other side never comes from the PDB.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
from oracle_pdb import pe_min  # noqa: E402

MAX_LIST = 40      # disagreements kept per category in the JSON (the count is always complete)


def keep(lst, item):
    if len(lst) < MAX_LIST:
        lst.append(item)


# =========================================================================== A. exception directory
def decode_range(md, pe, lo, hi):
    """Decode [lo, hi) as code followed, possibly, by jump tables.

    A table is located through the code, not guessed from where decoding fails: an instruction with
    a memory operand `[base + index*scale + disp]` whose displacement is an RVA inside (lo, hi) names
    a table start (the base register holds the image base).  Code ends at the first table start; the
    bytes from there to hi must be 4-byte RVAs into the code part (scale 4 tables), bytes of a
    scale-1 index table, or int3/nop padding.
    Returns dict(ok, why, code_end, tables, last, touches_stack)."""
    blob = pe.read(lo, hi - lo)
    pos, last, touches = 0, None, False
    starts = set()
    while pos < len(blob):
        tmin = min(s[0] for s in starts) if starts else None
        if tmin is not None and lo + pos >= tmin:
            break
        ins = next(md.disasm(blob[pos:pos + 16], lo + pos), None)
        if ins is None:
            return {"ok": False, "why": "undecodable byte at %#x" % (lo + pos), "code_end": lo + pos, "tables": len(starts),
                    "last": last, "touches_stack": touches}
        if tmin is not None and lo + pos + ins.size > tmin:
            if set(blob[pos:tmin - lo]) <= {0xCC, 0x90, 0x00}:
                pos = tmin - lo                # alignment padding in front of the table
                break
            return {"ok": False, "why": "instruction at %#x runs into the table at %#x" % (lo + pos, tmin),
                    "code_end": lo + pos, "tables": len(starts), "last": last, "touches_stack": touches}
        for op in ins.operands:
            if op.type == 3 and op.mem.index != 0 and lo + pos + ins.size <= op.mem.disp < hi:   # 3 = X86_OP_MEM
                starts.add((op.mem.disp, op.mem.scale))
        if ins.mnemonic in ("call", "push", "pop") or (ins.mnemonic in ("sub", "add", "lea", "and")
                                                       and ins.op_str.split(",")[0].strip() == "rsp"):
            touches = True
        last = ins.mnemonic
        pos += ins.size
    code_end = lo + pos
    if not starts:
        return {"ok": pos == len(blob), "why": None if pos == len(blob) else "stopped early", "code_end": code_end,
                "tables": 0, "last": last, "touches_stack": touches}
    bounds = sorted(starts) + [(hi, 0)]
    if bounds[0][0] != code_end:
        return {"ok": False, "why": "code ends at %#x, first table at %#x" % (code_end, bounds[0][0]), "code_end": code_end,
                "tables": len(starts), "last": last, "touches_stack": touches}
    for (t, scale), (nxt, _) in zip(bounds, bounds[1:]):
        chunk = blob[t - lo:nxt - lo]
        if scale == 4:
            n = len(chunk) // 4
            vals = struct.unpack_from("<%dI" % n, chunk) if n else ()
            good = 0
            for v in vals:
                if lo <= v < code_end:
                    good += 1
                else:
                    break
            rest = chunk[4 * good:]
            if good == 0 or (rest and set(rest) - {0xCC, 0x90, 0x00}):
                return {"ok": False, "why": "table at %#x: %d of %d entries point into the code part" % (t, good, n),
                        "code_end": code_end, "tables": len(starts), "last": last, "touches_stack": touches}
        # scale 1 or 2: an index table; its bytes are not checked further
    return {"ok": True, "why": None, "code_end": code_end, "tables": len(starts), "last": last, "touches_stack": touches}


def check_exception_table(pe, oracle):
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    funcs = [f for f in oracle["functions"] if f["ranges"]]
    by_start = collections.defaultdict(list)
    for f in funcs:
        by_start[f["pdb"]["rva"]].append(f)
    ranges = sorted({(f["pdb"]["rva"], f["pdb"]["rva"] + f["pdb"]["length"]) for f in funcs})
    starts = [r[0] for r in ranges]
    thunks = {t["rva"]: t for t in oracle["thunks"] if t["rva"] is not None}
    pubonly = collections.defaultdict(list)
    for s in oracle["public_only_code_symbols"]:
        if s["relation"] == "no_function_record":
            pubonly[s["rva"]].append(s)
    entries, problems = pe.function_table()
    groups = collections.defaultdict(list)
    for e in entries:
        groups[e["primary_begin"]].append(e)
    res = {"exception_entries": len(entries), "chained_entries": sum(1 for e in entries if e.get("chained")),
           "entry_groups": len(groups),
           "entries_per_group": dict(sorted(collections.Counter(len(g) for g in groups.values()).items())),
           "unwind_problems": problems,
           "pdb_function_records_with_range": len(funcs), "pdb_distinct_ranges": len(ranges),
           "group_vs_pdb": collections.Counter(), "pdb_vs_group": collections.Counter(), "chains": collections.Counter(),
           "lists": collections.defaultdict(list), "unexplained": []}
    project_starts = {f["pdb"]["rva"] for f in funcs if f["pdb"]["compiland_is_project_object"]}
    res["chains"]["entry groups at project functions"] = sum(1 for pb in groups if pb in project_starts)
    res["chains"]["entry groups at library functions"] = sum(1 for pb in groups if pb not in project_starts)

    def containing(rva):
        i = bisect.bisect_right(starts, rva) - 1
        if i >= 0 and ranges[i][0] <= rva < ranges[i][1]:
            return ranges[i]
        return None

    def bad(what, **kw):
        res["unexplained"].append({"check": "A", "what": what, **kw})

    # ---- every exception-entry group (a primary entry plus the entries chained to it) against the PDB
    for pb, grp in sorted(groups.items()):
        lo, hi = min(e["begin"] for e in grp), max(e["end"] for e in grp)
        pieces = sorted((e["begin"], e["end"]) for e in grp)
        contiguous = all(pieces[i][1] == pieces[i + 1][0] for i in range(len(pieces) - 1))
        kind = "single entry" if len(grp) == 1 else "primary entry with chained entries"
        here = by_start.get(pb)
        if len(grp) > 1:
            who = "project" if here and any(f["pdb"]["compiland_is_project_object"] for f in here) else "library"
            res["chains"]["functions with chained entries: %s code" % who] += 1
            res["chains"]["chained entries: %s code" % who] += len(grp) - 1
            res["chains"]["chained entries that start where another entry of the same function ends"] += sum(
                1 for i in range(1, len(pieces)) if pieces[i][0] == pieces[i - 1][1])
        if here:
            ends = {f["pdb"]["rva"] + f["pdb"]["length"] for f in here}
            names = [f["name"] for f in here][:3]
            if lo == pb and hi in ends and contiguous:
                cat = "%s: begin and end equal a PDB function record" % kind
            else:
                cat = "%s: begins at a PDB function record, extent differs" % kind
                keep(res["lists"][cat], {"pieces": pieces, "pdb_end": sorted(ends), "names": names})
                bad(cat, pieces=pieces, pdb_end=sorted(ends), names=names)
        elif pb in thunks:
            cat = "%s: begins at a PDB thunk record" % kind
        elif pb in pubonly:
            cat = "%s: begins at a public code symbol without a function record" % kind
            keep(res["lists"][cat], {"pieces": pieces, "names": [s["name"] for s in pubonly[pb]]})
        else:
            c = containing(pb)
            if c:
                cat = "%s: begins inside a PDB function record" % kind
                keep(res["lists"][cat], {"pieces": pieces, "inside": list(c), "names": [f["name"] for f in by_start[c[0]]][:3]})
                bad(cat, pieces=pieces, inside=list(c), names=[f["name"] for f in by_start[c[0]]][:3])
            else:
                cat = "%s: the PDB has no function, thunk or public code symbol there" % kind
                keep(res["lists"][cat], {"pieces": pieces})
                bad(cat, pieces=pieces)
        res["group_vs_pdb"][cat] += 1

    # ---- every distinct PDB range against the exception directory, and the end convention in bytes
    conv = collections.Counter()
    for i, (lo, hi) in enumerate(ranges):
        names = [f["name"] for f in by_start[lo]][:3]
        dec = decode_range(md, pe, lo, hi)
        ok, tables, last = dec["ok"], dec["tables"], dec["last"]
        if lo in groups:
            res["pdb_vs_group"]["PDB range has an exception entry at its start"] += 1
        else:
            if ok and not dec["touches_stack"]:
                cat = "no exception entry: leaf function (bytes hold no call and no stack adjustment)"
            else:
                cat = "no exception entry, but the bytes call, adjust the stack or do not decode"
                bad(cat, range=[lo, hi], names=names, why=dec["why"])
            res["pdb_vs_group"][cat] += 1
            keep(res["lists"][cat], {"range": [lo, hi], "names": names})
        if ok and not tables:
            conv["decode: instructions end exactly at the range end"] += 1
            conv["   last instruction %s" % (last if last in ("ret", "jmp", "int3", "call") else "other")] += 1
        elif ok:
            conv["decode: code, then jump tables found through the instructions that index them, end exactly at the range end"] += 1
        else:
            conv["decode: DOES NOT ACCOUNT for the range"] += 1
            keep(res["lists"]["decode does not account for the range"], {"range": [lo, hi], "names": names, "why": dec["why"]})
            bad("decode does not account for the range", range=[lo, hi], names=names, why=dec["why"])
        nxt = ranges[i + 1][0] if i + 1 < len(ranges) else None
        sec = pe.section_of(lo)
        limit = sec["rva"] + sec["vsize"] if sec else hi
        if nxt is not None and nxt < limit:
            limit = nxt
        if nxt is not None and hi > nxt:
            conv["gap: OVERLAP, the range ends after the next range starts"] += 1
            bad("ranges overlap", range=[lo, hi], next_start=nxt, names=names)
            continue
        if hi == limit:
            conv["gap: none, the next range (or the section end) is exactly at this range's end"] += 1
            continue
        seen, pos = set(), hi
        while pos < limit:
            if pos in thunks:
                seen.add("a thunk record")
                pos += thunks[pos]["length"] or 1
            elif pos in pubonly:
                seen.add("a public code symbol")
                pos += max((s["length"] or 1) for s in pubonly[pos])
            elif pos in groups:
                seen.add("an exception entry without PDB record")
                pos = max(e["end"] for e in groups[pos])
            else:
                one = next(md.disasm(pe.read(pos, 16), pos), None)
                if one is not None and one.mnemonic == "int3":
                    seen.add("int3")
                    pos += 1
                elif one is not None and one.mnemonic == "nop":
                    seen.add("nop")
                    pos += one.size
                elif pe.read(pos, 1) == b"\0" and not any(pe.read(pos, limit - pos)):
                    seen.add("zero bytes to the section end")
                    pos = limit
                else:
                    seen.add("OTHER BYTES")
                    keep(res["lists"]["gap with bytes nothing accounts for"],
                         {"after": [lo, hi], "at": pos, "next_start": nxt, "bytes": pe.read(pos, 16).hex(), "names": names})
                    bad("gap with bytes nothing accounts for", after=[lo, hi], at=pos, bytes=pe.read(pos, 16).hex())
                    break
        conv["gap: " + " + ".join(sorted(seen))] += 1
    res["end_convention"] = dict(sorted(conv.items()))
    res["ranges_an_inclusive_end_reading_would_make_overlap"] = conv.get(
        "gap: none, the next range (or the section end) is exactly at this range's end", 0)
    res["chains"] = dict(sorted(res["chains"].items()))
    res["group_vs_pdb"] = dict(sorted(res["group_vs_pdb"].items()))
    res["pdb_vs_group"] = dict(sorted(res["pdb_vs_group"].items()))
    res["lists"] = dict(res["lists"])
    return res


# =========================================================================== B. map file
MAP_ROW = re.compile(r"^ (?P<seg>[0-9a-f]{4}):(?P<off>[0-9a-f]{8})\s+(?P<name>\S+)\s+(?P<addr>[0-9a-f]{16})(?P<rest>.*)$")


def parse_map(path):
    out = {"preferred_base": None, "publics": [], "statics": [], "entry": None, "unparsed_symbol_lines": 0, "sections": []}
    mode = None
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(" Preferred load address is "):
            out["preferred_base"] = int(line.split()[-1], 16)
        elif "Publics by Value" in line:
            mode = "publics"
        elif line.strip() == "Static symbols":
            mode = "statics"
        elif line.strip() in ("Exports",) or line.startswith(" FIXUPS:"):
            mode = None
        elif line.startswith(" entry point at"):
            seg, off = line.split()[-1].split(":")
            out["entry"] = (int(seg, 16), int(off, 16))
        elif mode is None and re.match(r"^ [0-9a-f]{4}:[0-9a-f]{8} [0-9a-f]{8}H ", line):
            p = line.split()
            seg, off = p[0].split(":")
            out["sections"].append({"seg": int(seg, 16), "off": int(off, 16), "len": int(p[1][:-1], 16), "name": p[2], "class": p[3]})
        elif mode in ("publics", "statics") and line.strip():
            m = MAP_ROW.match(line)
            if not m:
                out["unparsed_symbol_lines"] += 1
                continue
            rest = m.group("rest").split()
            flags = [x for x in rest[:-1] if x in ("f", "i")] if rest else []
            out[mode].append({"seg": int(m.group("seg"), 16), "off": int(m.group("off"), 16),
                              "name": m.group("name").replace("\\177", "\x7f"),   # the map escapes byte 0x7F
                              "addr": int(m.group("addr"), 16), "function": "f" in flags, "inline": "i" in flags,
                              "object": rest[-1] if rest else None})
    return out


def check_map(pe, oracle, raw_publics, mp):
    base = mp["preferred_base"]
    res = {"preferred_base": hex(base) if base is not None else None, "pe_image_base": hex(pe.image_base),
           "base_equal": base == pe.image_base,
           "map_public_rows": len(mp["publics"]), "map_static_rows": len(mp["statics"]),
           "pdb_public_symbols": len(raw_publics),
           "unparsed_symbol_lines": mp["unparsed_symbol_lines"],
           "counts": collections.Counter(), "lists": collections.defaultdict(list), "unexplained": []}
    sec_rva = {s["index"]: s["rva"] for s in pe.sections}
    # A row whose address lies below the first section (in the image headers, mostly exactly at the
    # preferred load address) has no place in any section: the linker prints dropped symbols that
    # way, with a section offset that wraps around (seen for $unwind$... and __guard_fids__ rows).
    first = min(sec_rva.values())
    nowhere = [row for row in mp["publics"] + mp["statics"] if row["seg"] in sec_rva and 0 <= row["addr"] - base < first
               and (sec_rva[row["seg"]] + row["off"]) & 0xFFFFFFFF == row["addr"] - base]
    res["counts"]["map rows with an address in the image headers (symbol not placed in a section; not compared)"] = len(nowhere)
    res["counts"]["   of these in the public list"] = sum(1 for r in nowhere if r in mp["publics"])
    gone = {id(r) for r in nowhere}
    mp = dict(mp, publics=[r for r in mp["publics"] if id(r) not in gone], statics=[r for r in mp["statics"] if id(r) not in gone])
    for row in mp["publics"] + mp["statics"]:
        if row["seg"] in sec_rva:
            if row["addr"] - base != sec_rva[row["seg"]] + row["off"]:
                res["counts"]["map rows whose Rva+Base DIFFERS from section:offset"] += 1
                res["unexplained"].append({"check": "B", "what": "map row inconsistent in itself", "name": row["name"]})
            else:
                res["counts"]["map rows whose Rva+Base equals section:offset"] += 1
    if mp["entry"]:
        res["entry_equal_pe_header"] = sec_rva.get(mp["entry"][0], 0) + mp["entry"][1] == pe.entry_rva
    pdb_pub = collections.defaultdict(set)
    pdb_flag = {}
    for p in raw_publics:
        pdb_pub[p["name"]].add(p["rva"])
        pdb_flag[(p["name"], p["rva"])] = p["function"]
    common_rvas = set()
    map_names = set()
    map_only = []
    for row in mp["publics"]:
        map_names.add(row["name"])
        if row["seg"] == 0 or row["seg"] not in sec_rva:
            if row["name"] in pdb_pub and pdb_pub[row["name"]] == {None}:
                res["counts"]["absolute symbol: in the map's segment 0000 and without address in the PDB"] += 1
            elif row["name"] in pdb_pub:
                res["counts"]["absolute in the map, WITH an address in the PDB"] += 1
                res["unexplained"].append({"check": "B", "what": "absolute in map, address in PDB", "name": row["name"]})
            else:
                res["counts"]["absolute symbol only in the map"] += 1
                keep(res["lists"]["absolute symbol only in the map"], {"name": row["name"], "object": row["object"]})
            continue
        rva = row["addr"] - base
        if row["name"] in pdb_pub:
            if rva in pdb_pub[row["name"]]:
                res["counts"]["public in both, same address"] += 1
                common_rvas.add(rva)
                if pdb_flag[(row["name"], rva)] != row["function"]:
                    res["counts"]["   of these: function flag differs"] += 1
                    keep(res["lists"]["function flag differs"], {"name": row["name"], "rva": rva, "map_f": row["function"]})
            else:
                res["counts"]["public in both, DIFFERENT address"] += 1
                res["unexplained"].append({"check": "B", "what": "address differs", "name": row["name"], "map_rva": rva,
                                           "pdb_rva": sorted(x for x in pdb_pub[row["name"]] if x is not None)})
        else:
            map_only.append((row, rva))
    for row, rva in map_only:
        if rva in common_rvas:
            cat = "public only in the map, at an address where another name is in both"
        else:
            cat = "public only in the map, at an address with no common public"
        res["counts"][cat] += 1
        keep(res["lists"][cat], {"name": row["name"], "rva": rva, "object": row["object"]})
        res["unexplained"].append({"check": "B", "what": cat + " (why the PDB omits the name is not established)",
                                   "name": row["name"], "rva": rva, "object": row["object"]})
    for name, rvas in pdb_pub.items():
        if name not in map_names:
            res["counts"]["public only in the PDB"] += 1
            keep(res["lists"]["public only in the PDB"], {"name": name, "rva": sorted(x for x in rvas if x is not None)})
            res["unexplained"].append({"check": "B", "what": "public only in the PDB", "name": name})
    # static functions: the PDB has no public for them, the map lists them by decorated name
    static_at = collections.defaultdict(list)
    for row in mp["statics"]:
        if row["seg"] in sec_rva:
            static_at[row["addr"] - base].append(row)
    for f in oracle["functions"]:
        if "isStatic" in f["pdb"]["flags"] and f["ranges"]:
            rows = static_at.get(f["pdb"]["rva"], [])
            if any(r["function"] for r in rows):
                res["counts"]["PDB static function with a map static function symbol at its address"] += 1
            elif rows:
                res["counts"]["PDB static function with a map static non-function symbol at its address"] += 1
            else:
                cat = "PDB static function with no map static symbol at its address"
                res["counts"][cat] += 1
                keep(res["lists"][cat], {"name": f["name"], "rva": f["pdb"]["rva"], "funclet_of": f["pdb"]["funclet_of"]})
                res["unexplained"].append({"check": "B", "what": cat, "name": f["name"], "rva": f["pdb"]["rva"]})
    # every function-flagged map symbol (public or static) should be the start of something the oracle knows
    known = {f["pdb"]["rva"] for f in oracle["functions"] if f["ranges"]}
    known_thunk = {t["rva"] for t in oracle["thunks"]}
    known_pub = {s["rva"] for s in oracle["public_only_code_symbols"]}
    known_label = {lb["rva"]: lb["name"] for f in oracle["functions"] for lb in f["pdb"].get("labels", [])}
    fn_rvas = set()
    for row in mp["publics"] + mp["statics"]:
        if row["function"] and row["seg"] in sec_rva:
            rva = row["addr"] - base
            fn_rvas.add(rva)
            if rva in known:
                res["counts"]["map function symbol at the start of a PDB function record"] += 1
            elif rva in known_thunk:
                res["counts"]["map function symbol at a PDB thunk record"] += 1
            elif rva in known_pub:
                res["counts"]["map function symbol at a PDB public code symbol without function record"] += 1
            elif known_label.get(rva) == row["name"]:
                res["counts"]["map function symbol that is a PDB label of the same name inside a function record"] += 1
            else:
                res["counts"]["map function symbol where the oracle has nothing"] += 1
                item = {"name": row["name"], "rva": rva, "object": row["object"]}
                keep(res["lists"]["map function symbol where the oracle has nothing"], item)
                res["unexplained"].append({"check": "B", "what": "map function symbol unknown to the oracle", **item})
    res["counts"]["distinct PDB function start addresses"] = len(known)
    res["counts"]["   of these with a function-flagged map symbol at the same address"] = len(known & fn_rvas)
    for rva in sorted(known - fn_rvas):
        f = next(x for x in oracle["functions"] if x["ranges"] and x["pdb"]["rva"] == rva)
        keep(res["lists"]["PDB function start with no function-flagged map symbol"], {"name": f["name"], "rva": rva})
        res["unexplained"].append({"check": "B", "what": "PDB function start with no function-flagged map symbol",
                                   "name": f["name"], "rva": rva})
    res["counts"] = dict(sorted(res["counts"].items()))
    res["lists"] = dict(res["lists"])
    return res


# =========================================================================== C. class layout report
CLASS_HEAD = re.compile(r"^class (?P<name>.+)\tsize\((?P<size>\d+)\):$")
VFT_HEAD = re.compile(r"^(?P<cls>.+)::\$vftable@(?:(?P<base>.+)@)?:$")   # "...$vftable@:" or "...$vftable@Base@:"
ROW = re.compile(r"^\s*(?P<off>\d+)?\t(?P<bars>(?:\| )+)(?P<what>.*)$")
SLOT = re.compile(r"^\s*(?P<idx>\d+)\t\| &(?P<what>.*?)\s*$")


def parse_layout(paths):
    """Class layouts and vftable listings from /d1reportAllClassLayout output.  A class printed by
    several translation units must be printed identically; differences are listed."""
    classes, vftables, conflicts, unparsed, unnamed = {}, {}, [], 0, 0
    for path in paths:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        i = 0
        while i < len(lines):
            m = CLASS_HEAD.match(lines[i])
            v = VFT_HEAD.match(lines[i])
            if m:
                rec = {"name": m.group("name"), "size": int(m.group("size")), "fields": [], "bases": [], "virtual_bases": []}
                i += 1
                in_vbase = False
                while i < len(lines) and lines[i].strip():
                    ln = lines[i]
                    r = ROW.match(ln)
                    if ln.startswith("\t+--- (virtual base "):
                        in_vbase = True
                        rec["virtual_bases"].append({"name": ln[len("\t+--- (virtual base "):-1], "offset": None})
                    elif r:
                        depth = r.group("bars").count("|")
                        what = r.group("what").strip()
                        off = int(r.group("off")) if r.group("off") is not None else None
                        if in_vbase:
                            if off is not None and rec["virtual_bases"][-1]["offset"] is None:
                                rec["virtual_bases"][-1]["offset"] = off
                        elif depth == 1 and what.startswith("+--- (base class "):
                            rec["bases"].append({"name": what[len("+--- (base class "):-1], "offset": off})
                        elif depth == 1 and off is not None and not what.startswith(("+---", "{", "<")):
                            # a member of class type is printed as "<type> <name>"
                            rec["fields"].append({"name": what.split()[-1], "offset": off})
                    elif ln.strip() not in ("+---",) and not ln.startswith("\t| +---"):
                        unparsed += 1
                    i += 1
                if rec["name"].startswith("<unnamed"):
                    unnamed += 1          # the name identifies nothing; not comparable by name
                    continue
                if rec["name"] in classes and classes[rec["name"]] != rec:
                    conflicts.append("class " + rec["name"])
                classes[rec["name"]] = rec
            elif v:
                key = (v.group("cls"), v.group("base") or "")
                slots = []
                i += 1
                while i < len(lines) and lines[i].strip():
                    s = SLOT.match(lines[i])
                    if s:
                        slots.append(s.group("what"))
                    i += 1
                if key in vftables and vftables[key] != slots:
                    conflicts.append("vftable %s for %s" % key)
                vftables[key] = slots
            else:
                i += 1
    return classes, vftables, conflicts, unparsed, unnamed


def _dtor_names(layout_name):
    cls = layout_name[: -len("::{dtor}")]
    return {cls + "::`scalar deleting destructor'", cls + "::`vector deleting destructor'"}


def check_layout(oracle_classes, oracle_vtables, layout_paths, project_dir):
    classes, vftables, conflicts, unparsed, unnamed = parse_layout(layout_paths)
    res = {"layout_classes": len(classes), "layout_vftables": len(vftables),
           "layout_printed_differently_by_two_units": sorted(set(conflicts)),
           "layout_unnamed_types_not_compared": unnamed, "layout_lines_not_understood": unparsed,
           "counts": collections.Counter(), "lists": collections.defaultdict(list), "unexplained": []}
    by_name = collections.defaultdict(list)
    for c in oracle_classes["classes"]:
        by_name[c["name"]].append(c)
    pdir = project_dir.lower()

    def bad(what, **kw):
        res["unexplained"].append({"check": "C", "what": what, **kw})

    for name, lay in classes.items():
        cands = [c for c in by_name.get(name, []) if c["length"]]
        if not by_name.get(name):
            res["counts"]["layout class with no UDT record in the PDB (not compared)"] += 1
            continue
        if not cands:
            res["counts"]["layout class whose PDB records are forward declarations only (not compared)"] += 1
            continue
        if len(cands) > 1:
            res["counts"]["layout class with several different UDT records in the PDB (each compared)"] += 1
        project = any((c["defn_file"] or "").lower().startswith(pdir) for c in cands)
        tag = "project class" if project else "library class"
        for c in cands:
            res["counts"]["%s compared" % tag] += 1
            if c["length"] == lay["size"]:
                res["counts"]["%s: size equal" % tag] += 1
            else:
                res["counts"]["%s: SIZE DIFFERS" % tag] += 1
                bad("class size differs", cls=name, layout=lay["size"], pdb=c["length"])
            pdb_fields = sorted((f["name"], f["offset"]) for f in c["fields"] if f["data_kind"] == 7 and f["location_type"] == 4)
            lay_fields = sorted((f["name"], f["offset"]) for f in lay["fields"])
            if any(f["location_type"] == 6 for f in c["fields"]):
                res["counts"]["%s: has bit-fields (field comparison skipped)" % tag] += 1
            elif pdb_fields == lay_fields:
                res["counts"]["%s: all direct fields at equal offsets" % tag] += 1
                res["counts"]["%s: fields compared" % tag] += len(pdb_fields)
            else:
                res["counts"]["%s: FIELDS DIFFER" % tag] += 1
                bad("fields differ", cls=name, only_layout=[x for x in lay_fields if x not in pdb_fields][:6],
                    only_pdb=[x for x in pdb_fields if x not in lay_fields][:6])
            pdb_bases = sorted((b["name"], b["offset"]) for b in c["bases"] if not b["virtual"] and not b["indirect_virtual"])
            lay_bases = sorted((b["name"], b["offset"]) for b in lay["bases"])
            if pdb_bases == lay_bases:
                res["counts"]["%s: all non-virtual bases at equal offsets" % tag] += 1
                res["counts"]["%s: bases compared" % tag] += len(pdb_bases)
            else:
                res["counts"]["%s: BASES DIFFER" % tag] += 1
                bad("bases differ", cls=name, layout=lay_bases, pdb=pdb_bases)
            nv = sum(1 for b in c["bases"] if b["virtual"] or b["indirect_virtual"])
            if nv or lay["virtual_bases"]:
                res["counts"]["%s: has virtual bases (number compared; the PDB base record has no fixed offset)" % tag] += 1
                if nv != len(lay["virtual_bases"]):
                    bad("number of virtual bases differs", cls=name, layout=len(lay["virtual_bases"]), pdb=nv)

    # ---- vftables: the compiler's slot list against the functions behind the image's slots
    pure = collections.defaultdict(set)
    for c in oracle_classes["classes"]:
        for vf in c["virtual_functions"]:
            if vf["pure"]:
                pure[c["name"]].add(vf["name"])
    ov = collections.defaultdict(list)
    for t in oracle_vtables["vtables"]:
        ov[t["class_name"]].append(t)
    for (cls, base), lay_slots in sorted(vftables.items()):
        tabs = ov.get(cls, [])
        if base:
            tabs = [t for t in tabs if t["for_base"] and (t["for_base"] == base or t["for_base"].split("::")[-1] == base)]
        else:
            tabs = [t for t in tabs if not t["for_base"]]
        if not tabs:
            res["counts"]["layout vftable with no vftable symbol in the PDB (table is not in this image)"] += 1
            keep(res["lists"]["layout vftable not in this image"], {"cls": cls, "base": base})
            continue
        if len(tabs) > 1:
            res["counts"]["layout vftable matching SEVERAL PDB vftable symbols"] += 1
            bad("several vftable symbols match", cls=cls, base=base, symbols=[t["symbol"] for t in tabs])
            continue
        t = tabs[0]
        res["counts"]["vftables compared"] += 1
        if t["n_slots"] != len(lay_slots):
            res["counts"]["vftables: SLOT COUNT DIFFERS"] += 1
            bad("slot count differs", cls=cls, base=base, layout=len(lay_slots), pdb=t["n_slots"])
            continue
        res["counts"]["vftables: slot count equal"] += 1
        for i, what in enumerate(lay_slots):
            slot = t["slots"][i]
            names = set(slot["function_names"]) | set(slot["public_names"]) | {slot["thunk"] or ""}
            res["counts"]["slots compared"] += 1
            owner, _, member = what.rpartition("::")
            if what.startswith("thunk: "):
                target = what.split("goto ", 1)[-1]
                want = _dtor_names(target) if target.endswith("::{dtor}") else {target}
                if slot["kind"] == "thunk" and any(w in (slot["thunk"] or "") for w in want):
                    res["counts"]["slot: adjustor thunk to the same function"] += 1
                else:
                    res["counts"]["slot: THUNK EXPECTED, the image has something else"] += 1
                    bad("thunk slot differs", cls=cls, base=base, slot=i, layout=what, image=sorted(names), kind=slot["kind"])
            elif what.endswith("::{dtor}"):
                if names & _dtor_names(what):
                    res["counts"]["slot: deleting destructor of the same class"] += 1
                else:
                    res["counts"]["slot: DESTRUCTOR DIFFERS"] += 1
                    bad("destructor slot differs", cls=cls, base=base, slot=i, layout=what, image=sorted(names))
            elif what in names:
                res["counts"]["slot: same function name, address holds %s function record" % (
                    "more than one" if len(slot["function_names"]) > 1 else "one")] += 1
            elif "_purecall" in names and member in pure.get(owner, set()):
                res["counts"]["slot: pure virtual in the layout, _purecall in the image"] += 1
            else:
                res["counts"]["slot: FUNCTION DIFFERS"] += 1
                bad("slot function differs", cls=cls, base=base, slot=i, layout=what, image=sorted(names)[:4], kind=slot["kind"])
    res["counts"] = dict(sorted(res["counts"].items()))
    res["lists"] = dict(res["lists"])
    return res


# =========================================================================== driver
def process_cell(cdir, layout_dir, programs_dir):
    cdir = Path(cdir)
    truth = cdir / "truth"
    receipt = json.loads((cdir / "build_receipt.json").read_text(encoding="utf-8"))
    program = receipt["job"]["program"]
    oracle = json.loads((truth / "oracle_functions.json").read_text(encoding="utf-8"))
    vt = json.loads((truth / "oracle_vtables.json").read_text(encoding="utf-8"))
    cl = json.loads((truth / "oracle_classes.json").read_text(encoding="utf-8"))
    pubs = json.loads((truth / "oracle_publics.json").read_text(encoding="utf-8"))
    pe = pe_min.PE(cdir / (program + ".exe"))
    a = check_exception_table(pe, oracle)
    b = check_map(pe, oracle, pubs, parse_map(cdir / (program + ".map")))
    c = check_layout(cl, vt, sorted(Path(layout_dir).glob("*.layout.txt")), str(Path(programs_dir).resolve() / program))
    out = {"job": receipt["job"], "binary_sha256": oracle["binary_sha256"],
           "A_exception_table": a, "B_map_file": b, "C_class_layout": c,
           "unexplained_total": len(a["unexplained"]) + len(b["unexplained"]) + len(c["unexplained"])}
    (truth / "crosscheck.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cell_dir")
    ap.add_argument("--layout-dir", required=True)
    ap.add_argument("--programs-dir", default=str(HERE.parents[1] / "targets" / "source" / "cpp"))
    args = ap.parse_args(argv)
    out = process_cell(args.cell_dir, args.layout_dir, args.programs_dir)
    print("unexplained: A %d, B %d, C %d" % (len(out["A_exception_table"]["unexplained"]),
                                             len(out["B_map_file"]["unexplained"]), len(out["C_class_layout"]["unexplained"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
