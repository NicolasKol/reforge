"""Part 4: the same inventory comparison on Windows PE binaries with PDB truth.

Truth is the Windows-arm session's `oracle_functions.json` (read-only, schema
0.3+pdb.0, still a spike): one record per PDB function record, ranges as RVAs
with an EXCLUSIVE high. Tools report virtual addresses, so image_base is
added here and nowhere else.

Differences from the ELF grader, all forced by the truth:
  * identical-code folding puts several function records at one address;
    truth functions are therefore the DISTINCT ranges, each carrying the
    names of all records folded into it;
  * exception funclets are function records of their own;
  * thunk records are a separate list (start, length), not functions;
  * every record says whether its object file belongs to the project.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

from funcjudge_gcc import claims as C  # noqa: E402
from funcjudge_gcc import score as S  # noqa: E402
from adapters.ghidra_inventory.common import LAB_ROOT, read_binlist, sha256_file, split_rel  # noqa: E402
from funcjudge_gcc.grade import md_table, pct  # noqa: E402
from funcjudge_gcc.truth import TruthFunction, contains, merge  # noqa: E402

CLASSES = ["truth_entry", "truth_interior", "thunk_record", "other_exec", "non_exec"]


def pe_sections(path: Path):
    """(name, start_va, end_va, executable) for every section, plus image base."""
    data = path.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe:pe + 4] == b"PE\0\0"
    nsec, = struct.unpack_from("<H", data, pe + 6)
    opt_size, = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    magic, = struct.unpack_from("<H", data, opt)
    assert magic == 0x20B, "PE32+ expected"
    image_base, = struct.unpack_from("<Q", data, opt + 24)
    out = []
    for i in range(nsec):
        off = opt + opt_size + 40 * i
        name = data[off:off + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize, vaddr = struct.unpack_from("<II", data, off + 8)
        chars, = struct.unpack_from("<I", data, off + 36)
        out.append((name, image_base + vaddr, image_base + vaddr + vsize, bool(chars & 0x20000000)))
    return image_base, out


class PeTruth:
    def __init__(self, exe: Path, oracle_path: Path):
        o = json.loads(oracle_path.read_text(encoding="utf-8"))
        assert o["address_space"] == "rva" and o["range_end_convention"].startswith("exclusive")
        self.sha256 = sha256_file(exe)
        self.oracle_sha256 = o["binary_sha256"]
        self.oracle_version = o["oracle_version"]
        base, self.sections = pe_sections(exe)
        assert base == int(o["image_base"], 16)
        groups: dict[tuple[int, int], list[dict]] = defaultdict(list)
        self.records = 0
        for f in o["functions"]:
            if not f["ranges"]:
                continue
            assert len(f["ranges"]) == 1
            self.records += 1
            r = f["ranges"][0]
            groups[(base + int(r["low"], 16), base + int(r["high"], 16))].append(f)
        self.functions: list[TruthFunction] = []
        self.meta: dict[int, dict] = {}
        for (lo, hi), recs in sorted(groups.items()):
            names = sorted({r["name"] for r in recs})
            tf = TruthFunction(recs[0]["function_id"], names[0], recs[0]["verdict"], [(lo, hi)], lo, "pdb-record")
            self.functions.append(tf)
            self.meta[lo] = {"n_records": len(recs),
                             "project": any(r["pdb"]["compiland_is_project_object"] for r in recs),
                             "funclet": any(r["pdb"].get("funclet_of") for r in recs)}
        self.same_start_different_end = len({lo for lo, _ in groups}) != len(groups)
        self.thunks = [(base + t["rva"], base + t["rva"] + t["length"]) for t in o["thunks"]]
        self.t_union = merge([r for f in self.functions for r in f.ranges])

    def classify_start(self, addr: int) -> str:
        if addr in self.meta:
            return "truth_entry"
        if contains(self.t_union, addr):
            return "truth_interior"
        if any(s == addr for s, _ in self.thunks):
            return "thunk_record"
        for _n, s, e, x in self.sections:
            if s <= addr < e:
                return "other_exec" if x else "non_exec"
        return "non_exec"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--truth-root", required=True, help="folder holding <program>/<cell>/oracle_functions.json")
    ap.add_argument("--results", required=True)
    ap.add_argument("--ghidra-old", default="ghidra-12.0.3")
    ap.add_argument("--ghidra-new", default="ghidra-12.2")
    ap.add_argument("--rea", default="rea-6.10.1")
    a = ap.parse_args()
    results = Path(a.results)
    arms = {"ghidra-old": a.ghidra_old, "ghidra-new": a.ghidra_new, "rea": a.rea}
    T: list[str] = []
    rows_main, rows_cls, rows_diff, notes, rows_detail = [], [], [], [], []

    def fmt(rs):
        return " ".join(f"{x:#x}–{y:#x}" for x, y in (rs or []))
    rea_status = []
    for rel in read_binlist(a.list):
        program, cell = split_rel(rel)
        exe = LAB_ROOT / rel
        t = PeTruth(exe, Path(a.truth_root) / program / cell / "oracle_functions.json")
        if t.sha256 != t.oracle_sha256:
            notes.append(f"{program}/{cell}: analysed file is not the file the oracle describes")
            continue
        if t.same_start_different_end:
            notes.append(f"{program}/{cell}: two truth ranges share a start with different ends")
        n_proj = sum(1 for f in t.functions if t.meta[f.entry]["project"])
        notes.append(f"{program}/{cell}: {t.records} function records, {len(t.functions)} distinct ranges "
                     f"({n_proj} with a project record, {sum(1 for f in t.functions if t.meta[f.entry]['n_records'] > 1)} folded, "
                     f"{sum(1 for f in t.functions if t.meta[f.entry]['funclet'])} funclets), {len(t.thunks)} thunk records")
        per = {}
        for arm, folder in arms.items():
            base = results / folder / program / cell
            if arm == "rea":
                meta_p = base / "meta.json" if (base / "meta.json").exists() else base / "meta.failed.json"
                if not meta_p.exists():
                    rea_status.append([program, cell, "no result", "", ""])
                    continue
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                errs = meta["session"]["errors"]
                rea_status.append([program, cell, meta["status"], meta["session"].get("procedures_listed", ""),
                                   (errs[0].get("fatal") or errs[0].get("error") or "")[:300] if errs else ""])
                if meta["status"] != "ok":
                    continue
                per[arm], _ = C.rea_functions(base / "functions.jsonl", t.sha256, meta["rea_version_env"])
            else:
                if not (base / "body_ranges.jsonl").exists():
                    continue
                per[arm] = C.ghidra_from_body_ranges(base / "body_ranges.jsonl", t.sha256)
        for arm, cl in per.items():
            tr, cr = S.score_functions(t, cl)
            for scope in ("project", "library", "all"):
                sel = [r for r in tr if scope == "all" or t.meta[r["entry"]]["project"] == (scope == "project")]
                found = [r for r in sel if r["found"]]
                rows_main.append([program, cell, arm, scope, len(sel), len(found), pct(len(found), len(sel)),
                                  sum(1 for r in found if r.get("exact")),
                                  pct(sum(1 for r in found if r.get("exact")), len(sel)),
                                  sum(r.get("missing", 0) for r in found), sum(r.get("extra", 0) for r in found)])
            c = Counter(r["class"] for r in cr)
            rows_cls.append([program, cell, arm, len(cr)] + [c[k] for k in CLASSES]
                            + [pct(c["truth_entry"], c["truth_entry"] + c["truth_interior"] + c["other_exec"])])
        if "rea" in per and "ghidra-new" in per:
            dd = S.diff_function_claims(per["rea"], per["ghidra-new"])
            d = Counter(r["status"] for r in dd)
            by_entry = {f.entry: f for f in t.functions}
            for r in dd:
                if r["status"] != "different_body":
                    continue
                f = by_entry.get(r["address"])
                true_r = merge(f.ranges) if f else None
                left = merge([tuple(x) for x in r["left"]])
                right = merge([tuple(x) for x in r["right"]])
                rows_detail.append([
                    program, cell, f"{r['address']:#x}", f.name[:48] if f else t.classify_start(r["address"]),
                    ("project" if t.meta[f.entry]["project"] else "library") if f else "",
                    fmt(true_r), fmt(left), fmt(right),
                    "REA" if f and left == true_r else "stock" if f and right == true_r else "neither"])
            rows_diff.append([program, cell, "REA vs stock newer Ghidra"] + [d[k] for k in ("same_body", "different_body", "only_left", "only_right")])
        if "ghidra-old" in per and "ghidra-new" in per:
            d = Counter(r["status"] for r in S.diff_function_claims(per["ghidra-old"], per["ghidra-new"]))
            rows_diff.append([program, cell, "stock older vs newer Ghidra"] + [d[k] for k in ("same_body", "different_body", "only_left", "only_right")])

    T.append("## P1. Did REA's Linux container analyse the PE files?\n")
    T.append(md_table(["program", "cell", "status", "procedures listed", "first error"], rea_status))
    T.append("## P2. Function starts and extents against PDB truth (distinct function ranges)\n")
    T.append(md_table(["program", "cell", "arm", "scope", "true ranges", "starts found", "start recall", "exact extents",
                       "exact / true", "bytes missing", "bytes extra"], rows_main))
    T.append("## P3. What the claimed starts are\n")
    T.append("`truth_entry` start of a PDB function record. `truth_interior` inside one. `thunk_record` start of a PDB "
             "thunk record. `other_exec` other address in an executable section. `non_exec` elsewhere. "
             "Precision = truth_entry / (truth_entry + truth_interior + other_exec).\n")
    T.append(md_table(["program", "cell", "arm", "claims"] + CLASSES + ["precision"], rows_cls))
    T.append("## P4. Function-by-function differences between arms\n")
    T.append(md_table(["program", "cell", "comparison", "same body", "different body", "only left", "only right"], rows_diff))
    T.append("## P5. Every function body on which REA and stock Ghidra of the same version differ\n")
    T.append(md_table(["program", "cell", "address", "function (truth)", "scope", "true range [start, end)",
                       "REA body", "stock body", "which equals truth"], rows_detail))
    T.append("## Truth notes\n")
    T += [f"- {n}" for n in notes]
    out = results / "grade"
    out.mkdir(parents=True, exist_ok=True)
    (out / "tables_pe.md").write_text("\n".join(T) + "\n", encoding="utf-8")
    print(f"wrote {out / 'tables_pe.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
