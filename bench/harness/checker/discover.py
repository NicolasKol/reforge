"""Discovery pass: what do the benchmark's functions and globals look like?

Reads every debug ELF of t01..t15 (O0..O3) with pyelftools and prints/serialises:
- data objects (STT_OBJECT) per binary, with section, size, and DWARF type summary;
- per function (oracle ACCEPT + symbol table): prototype from DWARF, libc callees (PLT relocs
  referenced from the function body are found later with angr; here we only list imports);
- whether the stripped binary's loadable sections are byte-identical to the debug binary's.
Output: <out>/discovery.json and a short text summary on stdout.
"""
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from elftools.elf.elffile import ELFFile

ART = Path(sys.argv[1])          # .../rerun_2026-11-27/artifacts/synthetic
OUT = Path(sys.argv[2])
LEVELS = ["O0", "O1", "O2", "O3"]


def sections_digest(path):
    with open(path, "rb") as fh:
        elf = ELFFile(fh)
        d = {}
        for s in elf.iter_sections():
            if s["sh_flags"] & 0x2 and s["sh_type"] != "SHT_NOBITS":  # SHF_ALLOC
                d[s.name] = (s["sh_addr"], hashlib.sha256(s.data()).hexdigest())
        return d


def symbols(elf):
    tab = elf.get_section_by_name(".symtab")
    out = []
    secs = list(elf.iter_sections())
    for s in tab.iter_symbols():
        t = s["st_info"]["type"]
        if t not in ("STT_FUNC", "STT_OBJECT"):
            continue
        shndx = s["st_shndx"]
        sec = secs[shndx].name if isinstance(shndx, int) else str(shndx)
        out.append(dict(name=s.name, type=t, bind=s["st_info"]["bind"], addr=s["st_value"],
                        size=s["st_size"], section=sec))
    return out


def type_desc(die, depth=0):
    """Compact recursive description of a DWARF type DIE."""
    if die is None:
        return {"k": "void"}
    if depth > 6:
        return {"k": "deep"}
    tag = die.tag
    nxt = die.get_DIE_from_attribute("DW_AT_type") if "DW_AT_type" in die.attributes else None
    name = die.attributes["DW_AT_name"].value.decode() if "DW_AT_name" in die.attributes else None
    size = die.attributes["DW_AT_byte_size"].value if "DW_AT_byte_size" in die.attributes else None
    if tag in ("DW_TAG_typedef", "DW_TAG_const_type", "DW_TAG_volatile_type", "DW_TAG_restrict_type"):
        d = type_desc(nxt, depth + 1)
        if tag == "DW_TAG_typedef":
            d = dict(d, typedef=name)
        return d
    if tag == "DW_TAG_base_type":
        enc = die.attributes["DW_AT_encoding"].value
        return {"k": "base", "name": name, "size": size, "enc": enc}
    if tag == "DW_TAG_pointer_type":
        tgt = type_desc(nxt, depth + 1) if nxt is not None else {"k": "void"}
        return {"k": "ptr", "to": tgt, "size": 8}
    if tag == "DW_TAG_enumeration_type":
        return {"k": "enum", "name": name, "size": size}
    if tag in ("DW_TAG_structure_type", "DW_TAG_union_type"):
        members = []
        if depth < 3:
            for c in die.iter_children():
                if c.tag == "DW_TAG_member":
                    t = c.get_DIE_from_attribute("DW_AT_type")
                    off = c.attributes.get("DW_AT_data_member_location")
                    members.append({"name": c.attributes["DW_AT_name"].value.decode() if "DW_AT_name" in c.attributes else None,
                                    "off": off.value if off is not None else 0,
                                    "t": type_desc(t, depth + 1)})
        return {"k": "struct" if tag == "DW_TAG_structure_type" else "union", "name": name, "size": size, "members": members}
    if tag == "DW_TAG_array_type":
        dims = []
        for c in die.iter_children():
            if c.tag == "DW_TAG_subrange_type":
                if "DW_AT_upper_bound" in c.attributes:
                    dims.append(c.attributes["DW_AT_upper_bound"].value + 1)
                elif "DW_AT_count" in c.attributes:
                    dims.append(c.attributes["DW_AT_count"].value)
                else:
                    dims.append(None)
        return {"k": "array", "dims": dims, "of": type_desc(nxt, depth + 1)}
    if tag == "DW_TAG_subroutine_type":
        return {"k": "func"}
    return {"k": tag}


def has_ptr(t):
    k = t.get("k")
    if k in ("ptr", "func"):
        return True
    if k == "array":
        return has_ptr(t["of"])
    if k in ("struct", "union"):
        return any(has_ptr(m["t"]) for m in t["members"])
    return False


def dwarf_info(elf):
    """Prototypes of defined subprograms and types of variables, keyed by name (+ decl line)."""
    dw = elf.get_dwarf_info()
    funcs, vars_ = [], []
    for cu in dw.iter_CUs():
        lp = dw.line_program_for_CU(cu)
        files = {}
        if lp:
            fes = lp["file_entry"]
            base = 1 if lp.header["version"] < 5 else 0
            for i, fe in enumerate(fes):
                files[i + base] = fe.name.decode()
        stack = []
        for die in cu.iter_DIEs():
            if die.tag == "DW_TAG_subprogram" and "DW_AT_name" in die.attributes and \
               ("DW_AT_low_pc" in die.attributes or "DW_AT_ranges" in die.attributes):
                params = []
                variadic = False
                for c in die.iter_children():
                    if c.tag == "DW_TAG_formal_parameter":
                        t = c.get_DIE_from_attribute("DW_AT_type") if "DW_AT_type" in c.attributes else None
                        params.append({"name": c.attributes["DW_AT_name"].value.decode() if "DW_AT_name" in c.attributes else None,
                                       "t": type_desc(t)})
                    elif c.tag == "DW_TAG_unspecified_parameters":
                        variadic = True
                rt = die.get_DIE_from_attribute("DW_AT_type") if "DW_AT_type" in die.attributes else None
                low = die.attributes["DW_AT_low_pc"].value if "DW_AT_low_pc" in die.attributes else None
                funcs.append({"name": die.attributes["DW_AT_name"].value.decode(),
                              "decl_file": files.get(die.attributes["DW_AT_decl_file"].value) if "DW_AT_decl_file" in die.attributes else None,
                              "decl_line": die.attributes.get("DW_AT_decl_line").value if "DW_AT_decl_line" in die.attributes else None,
                              "decl_column": die.attributes.get("DW_AT_decl_column").value if "DW_AT_decl_column" in die.attributes else None,
                              "external": bool(die.attributes.get("DW_AT_external").value) if "DW_AT_external" in die.attributes else False,
                              "low_pc": low, "params": params, "variadic": variadic, "ret": type_desc(rt)})
            if die.tag == "DW_TAG_variable" and "DW_AT_location" in die.attributes and "DW_AT_name" in die.attributes:
                loc = die.attributes["DW_AT_location"]
                if loc.form == "DW_FORM_exprloc" and loc.value and loc.value[0] == 0x03:  # DW_OP_addr
                    addr = int.from_bytes(bytes(loc.value[1:9]), "little")
                    t = die.get_DIE_from_attribute("DW_AT_type")
                    td = type_desc(t)
                    parent = die.get_parent()
                    vars_.append({"name": die.attributes["DW_AT_name"].value.decode(), "addr": addr,
                                  "in_function": parent.attributes["DW_AT_name"].value.decode() if parent.tag == "DW_TAG_subprogram" and "DW_AT_name" in parent.attributes else None,
                                  "t": td, "has_ptr": has_ptr(td)})
    return funcs, vars_


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    result = {}
    for tdir in sorted(ART.iterdir()):
        if not tdir.is_dir() or not tdir.name.startswith("t"):
            continue
        result[tdir.name] = {}
        for lv in LEVELS:
            dbg = tdir / lv / "debug" / "bin" / tdir.name
            strp = tdir / lv / "stripped" / "bin" / tdir.name
            with open(dbg, "rb") as fh:
                elf = ELFFile(fh)
                syms = symbols(elf)
                funcs, vars_ = dwarf_info(elf)
                imports = []
                ds = elf.get_section_by_name(".dynsym")
                for s in ds.iter_symbols():
                    if s.name and s["st_shndx"] == "SHN_UNDEF":
                        imports.append(s.name)
            dd, sd = sections_digest(dbg), sections_digest(strp)
            same = {k: dd[k] == sd.get(k) for k in dd}
            oracle = json.load(open(tdir / lv / "debug" / "oracle" / "oracle_functions.json"))
            result[tdir.name][lv] = dict(symbols=syms, dwarf_funcs=funcs, dwarf_vars=vars_, imports=sorted(imports),
                                         strip_identical={k: v for k, v in same.items()},
                                         oracle=[{k: f[k] for k in ("function_id", "name", "decl_file", "decl_line", "decl_column", "ranges", "verdict", "reasons")}
                                                 for f in oracle["functions"]])
    json.dump(result, open(OUT / "discovery.json", "w"), indent=1)

    # ---- summary
    imp = Counter()
    nonident = []
    for t, lvs in result.items():
        for lv, r in lvs.items():
            imp.update(r["imports"])
            for k, v in r["strip_identical"].items():
                if not v:
                    nonident.append((t, lv, k))
    print("imports (binaries using):", dict(imp.most_common()))
    print("alloc sections differing debug vs stripped:", nonident[:20], len(nonident))
    for t, lvs in result.items():
        r = lvs["O0"]
        acc = [f for f in r["oracle"] if f["verdict"] == "ACCEPT"]
        objs = [s for s in r["symbols"] if s["type"] == "STT_OBJECT" and s["section"] in (".data", ".bss", ".rodata")
                and not s["name"].startswith("_") and s["name"] not in ("completed.0",)]
        print(f"{t}: O0 accept={len(acc)} objs=" + ", ".join(f"{s['name']}[{s['section']},{s['size']}]" for s in objs))


if __name__ == "__main__":
    main()
