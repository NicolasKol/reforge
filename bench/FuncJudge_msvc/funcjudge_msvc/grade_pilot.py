"""
grade_pilot.py - grade claims against the PDB oracle of an OpenTTD pilot build.

Two uses:
  1. baseline (run_pilot.py):  python grade_pilot.py baseline --release 15.3 --config P
     copies <lab>/claims/<rel>_<cfg>/ (claims from the analyst copy) into the truth side and runs the
     spike's grade_claims.process_cell unchanged, then breaks the result down by origin class.
     Writes <lab>/truth/<rel>/<cfg>/claims/grades.json and grades_by_origin.json (truth side).
  2. hand-over (tool developers):  python grade_pilot.py grade <claims.jsonl> [--json]
     finds the build by the claims' binary_sha256, grades every claim, and prints ONLY aggregate counts
     (per kind, route, grade and origin class).  No addresses, names or other truth records are printed
     or written anywhere the caller is meant to read.  The per-claim detail stays in
     <lab>/truth/<rel>/<cfg>/grading/<stamp>/ for the truth side to inspect.

Claim format (one JSON object per line):
  {"binary_sha256": <sha256 of the analyst exe>, "kind": "function_start" | "function_name",
   "address": <RVA, int>, "value": <name or null>, "route": <free text>, "attrs": {...}}
  function_start: attrs.extent_end (exclusive RVA) is optional; if present it is graded too.
  function_name with attrs.class_rtti_name and attrs.slot (the vslot route's shape): graded by the
      spike's rules (owner class, slot, folding).
  function_name otherwise: value is a qualified C++ name (e.g. "Vehicle::OnNewDay"); graded right when
      a PDB function record at the address carries exactly that name (RIGHT_UNIQUE / RIGHT_FOLDED),
      or exactly that name after removing template arguments and parameters (RIGHT_LOOSE).
  function_pair / data_pair (2026-11-29 / -30): claimed on the newer build, attrs.counterpart = {binary_sha256,
      address} in the older one; see grade_pair, grade_data_pair, and grade_pair_loose (second identity when the
      releases differ, from identity_pilot.py).  --dev-detail adds non-right claim classes on declared dev pairs.
Every grade is computed by code from recorded checks; see grade_plain_name.
"""
from __future__ import annotations

import argparse
import hashlib
import bisect
import collections
import json
import re
import shutil
import sys
import time
from pathlib import Path
from targets.lab import lab

HERE = Path(__file__).resolve().parent
from funcjudge_msvc import grade_claims  # noqa: E402  (unchanged)

import os
LAB = lab("openttd")


KW = re.compile(r"\b(?:class|struct|union|enum) ")
SCOPE = re.compile(r"`[^`']*?__cdecl ([^`'(]+)\([^`']*?\)(?: const)?'")


def norm_class(s):
    """One spelling for a C++ class name from RTTI undecoration and from PDB type records.  RTTI keeps
    class/struct/union/enum inside template arguments and spells function-local scopes as
    `public: virtual void __cdecl X::F(args)'; the PDB drops class/struct (keeps enum) and writes `X::F'."""
    if not s:
        return s
    return SCOPE.sub(lambda m: "`%s'" % m.group(1).strip(), KW.sub("", s))


def make_gradeview(tdir):
    """A copy of the oracle files with class names in one spelling (norm_class), for the spike's grader.
    The oracle files themselves are not changed.  Returns (view dir, control counts)."""
    view = tdir / "gradeview"
    (view / "truth").mkdir(parents=True, exist_ok=True)
    src = tdir / "truth"
    of = json.loads((src / "oracle_functions.json").read_text(encoding="utf-8"))
    vt = json.loads((src / "oracle_vtables.json").read_text(encoding="utf-8"))
    cl = json.loads((src / "oracle_classes.json").read_text(encoding="utf-8"))
    udt_raw = {c["name"] for c in cl["classes"]}
    td = [v["class_name"] for v in vt["type_descriptors"].values() if v["class_name"]]
    for f in of["functions"]:
        f["pdb"]["class_name"] = norm_class(f["pdb"]["class_name"])
    for t in vt["vtables"]:
        t["class_name"] = norm_class(t["class_name"])
    for v in vt["type_descriptors"].values():
        v["class_name"] = norm_class(v["class_name"])
    for c in cl["classes"]:
        c["name"] = norm_class(c["name"])
        for b in c["bases"]:
            b["name"] = norm_class(b["name"])
    udt = {c["name"] for c in cl["classes"]}
    ctrl = {"type descriptors": len(td), "type descriptor names equal to a PDB type name, raw": sum(t in udt_raw for t in td),
            "type descriptor names equal to a PDB type name, both normalised": sum(norm_class(t) in udt for t in td),
            "vftable symbols": len(vt["vtables"]),
            "vftable class names equal to a PDB type name, both normalised": sum(t["class_name"] in udt for t in vt["vtables"])}
    for n, d in (("oracle_functions.json", of), ("oracle_vtables.json", vt), ("oracle_classes.json", cl)):
        (view / "truth" / n).write_text(json.dumps(d), encoding="utf-8")
    (view / "normalisation_control.json").write_text(json.dumps(ctrl, indent=1), encoding="utf-8")
    return view, ctrl


def load_oracle_index(tdir):
    o = json.loads((tdir / "truth" / "oracle_functions.json").read_text(encoding="utf-8"))
    funcs = [f for f in o["functions"] if f["ranges"]]
    by_rva = collections.defaultdict(list)
    for f in funcs:
        by_rva[f["pdb"]["rva"]].append(f)
    return o, by_rva


def origin_at(recs):
    s = {r["origin"] for r in recs}
    return next(iter(s)) if len(s) == 1 else ("mixed" if s else "none")


def by_origin(tdir, grades):
    _, by_rva = load_oracle_index(tdir)
    out = {"name_grades": collections.defaultdict(collections.Counter), "start_grades": collections.defaultdict(collections.Counter),
           "start_coverage": collections.defaultdict(collections.Counter)}
    for g in grades["claims"]:
        o = origin_at(by_rva.get(g["address"], []))
        if g["kind"] == "function_name":
            out["name_grades"][o][g["grade"]] += 1
            out["name_grades"][o]["claims"] += 1
        else:
            out["start_grades"][o]["%s -> %s" % (g["route"].split(":")[0], g["grade"])] += 1
    claimed = {g["address"]: g["route"] for g in grades["claims"] if g["kind"] == "function_start"}
    for a, recs in by_rva.items():
        o = origin_at(recs)
        out["start_coverage"][o]["distinct starts"] += 1
        r = claimed.get(a)
        out["start_coverage"][o]["found: exception directory" if r == "pdata" else "found: gap walk" if r else "not found"] += 1
    return {k: {o: dict(c) for o, c in v.items()} for k, v in out.items()}


def baseline(release, config):
    tdir = LAB / "truth" / release / config
    src = LAB / "claims" / ("%s_%s" % (release, config))
    t0 = time.perf_counter()
    view, ctrl = make_gradeview(tdir)
    vdst = view / "claims"
    vdst.mkdir(exist_ok=True)
    for n in ("claims.jsonl", "claims_meta.json"):
        shutil.copyfile(src / n, vdst / n)
    grade_claims.process_cell(view)
    dst = tdir / "claims"
    dst.mkdir(exist_ok=True)
    shutil.copyfile(vdst / "grades.json", dst / "grades.json")
    g = json.loads((dst / "grades.json").read_text(encoding="utf-8"))
    bo = by_origin(tdir, g)
    bo["class_name_normalisation_control"] = ctrl
    bo["seconds"] = round(time.perf_counter() - t0, 1)
    (dst / "grades_by_origin.json").write_text(json.dumps(bo, indent=1), encoding="utf-8")
    print(release, config, g["name_claims"], g["name_grades"])
    return g, bo


# --------------------------------------------------------------------------- hand-over grading command
STRIP = re.compile(r"<[^<>]*>")


def loose(n):
    n = n or ""
    prev = None
    while prev != n:
        prev, n = n, STRIP.sub("", n)
    return n.split("(")[0].strip()


def grade_plain_name(ch):
    if ch["entity"] != "function_start":
        return {"thunk": "WRONG_THUNK_START", "inside_function": "WRONG_NOT_A_FUNCTION_START",
                "public_code": "UNGRADABLE_NO_FUNCTION_RECORD", "none": "WRONG_NOT_A_FUNCTION_START"}[ch["entity"]]
    if ch["exact_name_at_address"]:
        return "RIGHT_UNIQUE" if ch["records_at_address"] == 1 else "RIGHT_FOLDED"
    if ch["loose_name_at_address"]:
        return "RIGHT_LOOSE"
    return "WRONG_NAME"


MIN_GROUP = 25          # no result is broken down below this many claims (see grade_file)
ANALYST_LOG = LAB.parent / "openttd_analyst" / "GRADER_LOG.jsonl"
TRUTH_LOG = LAB / "truth" / "grader_log.jsonl"
PAIR_GRADES = ("RIGHT_PAIR", "RIGHT_PAIR_FOLDED", "WRONG_PAIR", "NO_COUNTERPART", "RIGHT_THUNK_PAIR", "WRONG_THUNK_PAIR",
               "NO_COUNTERPART_THUNK", "THUNK_NEW", "THUNK_OLD", "NOT_A_FUNCTION_START_NEW", "NOT_A_FUNCTION_START_OLD")
RIGHT_PAIRS = ("RIGHT_PAIR", "RIGHT_PAIR_FOLDED", "RIGHT_THUNK_PAIR")
DEV_PAIRS_FILE = LAB / "truth" / "dev_pairs.json"     # truth owner decides which (old, new) build pairs allow --dev-detail
SIZE_CLASSES = ((16, "<16 bytes"), (64, "16-63 bytes"), (256, "64-255 bytes"), (1024, "256-1023 bytes"))


def size_class(n):
    for lim, lab in SIZE_CLASSES:
        if n is not None and n < lim:
            return lab
    return ">=1024 bytes" if n is not None else "unknown"


def data_category(names):
    """Coarse class of a data public by its decorated name (visible in any symbol-less tool's terms too)."""
    for n in sorted(names):
        if n.startswith("??_C@"):
            return "string literal"
        if n.startswith("??_7") or n.startswith("??_8"):
            return "vftable/vbtable"
        if n.startswith("??_R"):
            return "RTTI"
    return "other data"


def find_build(sha):
    for rd in sorted((LAB / "truth").iterdir()):
        if not rd.is_dir():
            continue
        for cd in sorted(p for p in rd.iterdir() if p.is_dir()):
            r = cd / "build_receipt.json"
            if r.is_file() and json.loads(r.read_text(encoding="utf-8")).get("artifacts", {}).get("exe", {}).get("sha256") == sha:
                return rd.name, cd.name, cd
    return None


class Side:
    """One build's oracle, indexed for grading: records per start address, entity of any address, and the
    pairing keys (decorated name, else the qualified name in norm_class spelling)."""
    def __init__(self, tdir):
        self.o, self.by_rva = load_oracle_index(tdir)
        self.ranges = sorted({(f["pdb"]["rva"], f["pdb"]["rva"] + f["pdb"]["length"]) for fs in self.by_rva.values() for f in fs})
        self.starts = [r[0] for r in self.ranges]
        self.thunks = {t["rva"] for t in self.o["thunks"] if t["rva"] is not None}
        self.pubonly = {s["rva"] for s in self.o["public_only_code_symbols"] if s["relation"] == "no_function_record"}
        self.keys_at = {a: {pair_key(r) for r in recs} for a, recs in self.by_rva.items()}
        self.all_keys = set().union(*self.keys_at.values()) if self.keys_at else set()
        self.thunk_names = collections.defaultdict(set)
        for t in self.o["thunks"]:
            if t["rva"] is not None and t.get("name"):
                self.thunk_names[t["rva"]].add(t["name"])
        self.all_thunk_names = set().union(*self.thunk_names.values()) if self.thunk_names else set()
        self.tdir = tdir
        self._data = None

    def data(self):
        """Public data symbols (oracle_publics.json, code=False): {rva: names}, sorted extents, all names."""
        if self._data is None:
            pubs = json.loads((self.tdir / "truth" / "oracle_publics.json").read_text(encoding="utf-8"))
            at = collections.defaultdict(set)
            ext = []
            for x in pubs:
                if x.get("code") or x.get("function") or x.get("rva") is None:
                    continue
                at[x["rva"]].add(x["name"])
                ext.append((x["rva"], x["rva"] + max(1, x.get("length") or 1)))
            ext.sort()
            self._data = {"at": at, "starts": [e[0] for e in ext], "ext": ext, "names": set().union(*at.values()) if at else set()}
        return self._data

    def data_entity(self, a):
        d = self.data()
        if a in d["at"]:
            return "data_start"
        i = bisect.bisect_right(d["starts"], a) - 1
        if i >= 0 and d["ext"][i][0] <= a < d["ext"][i][1]:
            return "inside_data"
        return "code" if self.entity(a) != "none" else "none"

    def entity(self, a):
        if a in self.by_rva:
            return "function_start"
        if a in self.thunks:
            return "thunk"
        if a in self.pubonly:
            return "public_code"
        i = bisect.bisect_right(self.starts, a) - 1
        return "inside_function" if i >= 0 and self.ranges[i][0] <= a < self.ranges[i][1] else "none"


def pair_key(r):
    return r["linkage_name"] or norm_class(r["name"])


def grade_pair(new, old, b, a):
    """Checks and grade of one function_pair claim (b in the newer build, a in the older one)."""
    eb, ea = new.entity(b), old.entity(a)
    if eb == "thunk" and ea == "thunk":
        # import thunks carry the import's name, adjustor thunks the adjusted method's: same rule as functions
        tb, ta = new.thunk_names.get(b, set()), old.thunk_names.get(a, set())
        if not tb & old.all_thunk_names:
            return "NO_COUNTERPART_THUNK"
        return "RIGHT_THUNK_PAIR" if tb & ta else "WRONG_THUNK_PAIR"
    if eb != "function_start":
        return "THUNK_NEW" if eb == "thunk" else "NOT_A_FUNCTION_START_NEW"
    if ea != "function_start":
        return "THUNK_OLD" if ea == "thunk" else "NOT_A_FUNCTION_START_OLD"
    kb, ka = new.keys_at[b], old.keys_at[a]
    if not kb & old.all_keys:
        return "NO_COUNTERPART"
    if kb & ka:
        return "RIGHT_PAIR" if len(new.by_rva[b]) == 1 and len(old.by_rva[a]) == 1 else "RIGHT_PAIR_FOLDED"
    return "WRONG_PAIR"


def grade_data_pair(new, old, b, a):
    """data_pair: b a public data symbol of the newer build, a of the older; identity is the decorated name."""
    eb, ea = new.data_entity(b), old.data_entity(a)
    if eb != "data_start":
        return "INSIDE_DATA_OBJECT_NEW" if eb == "inside_data" else "NOT_A_DATA_SYMBOL_NEW"
    if ea != "data_start":
        return "INSIDE_DATA_OBJECT_OLD" if ea == "inside_data" else "NOT_A_DATA_SYMBOL_OLD"
    nb, na = new.data()["at"][b], old.data()["at"][a]
    if not nb & old.data()["names"]:
        return "NO_COUNTERPART"
    if nb & na:
        return "RIGHT_DATA_PAIR" if len(nb) == 1 and len(na) == 1 else "RIGHT_DATA_PAIR_FOLDED"
    return "WRONG_DATA_PAIR"


def grade_pair_loose(strict, ident, b, a):
    """Second, looser identity for pairs across releases (identity_pilot.py): a counterpart whose decorated name
    changed (signature, const) is found by its qualified name, a renamed one by its source declaration carried
    through the source diff.  Returns (grade, which identity made it right or None)."""
    if strict in RIGHT_PAIRS or strict.startswith(("THUNK", "NOT_A", "NO_COUNTERPART_THUNK", "WRONG_THUNK")):
        return strict, None
    v = ident.get(b) or {"strict": [], "qualified": [], "qualified_unique": False, "source": [], "source_unique": False}
    q = v["qualified"] if v["qualified_unique"] else []
    sr = v["source"] if v["source_unique"] else []
    if q and sr and q != sr:
        return ("AMBIGUOUS_LOOSE", None) if a in q or a in sr else ("WRONG_PAIR", None)
    if strict == "WRONG_PAIR":
        # a strict counterpart exists elsewhere; only both loose identities together overrule it
        return ("RIGHT_PAIR_LOOSE", "qualified+source") if a in q and a in sr else ("WRONG_PAIR", None)
    if a in q or a in sr:
        return "RIGHT_PAIR_LOOSE", "+".join(x for x, ok in (("qualified", a in q), ("source", a in sr)) if ok)
    if a in v["qualified"] or a in v["source"]:
        return "AMBIGUOUS_LOOSE", None
    if v["strict"] or v["qualified"] or v["source"]:
        return "WRONG_PAIR", None
    return "NO_COUNTERPART", None


def fold_groups(counter_by_group, min_group=MIN_GROUP):
    """{group: Counter(grade)} -> groups with at least min_group claims as they are, the rest summed into
    'other (groups under N claims)'; that bucket itself is shown only if it reaches N."""
    out, other, n_small = {}, collections.Counter(), 0
    for g, c in sorted(counter_by_group.items()):
        if sum(c.values()) >= min_group:
            out[g] = dict(c)
        else:
            other.update(c)
            n_small += 1
    if n_small:
        key = "other (%d groups under %d claims)" % (n_small, min_group)
        out[key] = dict(other) if sum(other.values()) >= min_group else {"claims": sum(other.values()), "note": "below the minimum, counted only in the kind's totals"}
    return out


def log_consultation(path, claims, extra):
    h = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": os.environ.get("REFORGE_GRADER_WHO", "unspecified"), "claims_file": str(path), "claims_file_sha256": h, "claims": len(claims),
             "kinds": dict(collections.Counter(c.get("kind") for c in claims)), **extra}
    for p in (ANALYST_LOG, TRUTH_LOG):
        try:
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass
    return entry


def fold_origin_counts(d, min_group):
    """{origin: [functions, right]} -> origins under min_group functions merged into 'other'."""
    for k in [k for k, x in d.items() if x[0] < min_group]:
        x = d.pop(k)
        o = d.setdefault("other (origins under %d functions)" % min_group, [0, 0])
        o[0] += x[0]
        o[1] += x[1]
    return d


def loose_block(er, ident, new, old, min_group):
    right_b = {r["address"] for r in er if r["loose"] in RIGHT_PAIRS + ("RIGHT_PAIR_LOOSE",)}
    den = {b for b in new.by_rva if (ident.get(b) or {}).get("strict") or (ident.get(b) or {}).get("qualified_unique")
           or (ident.get(b) or {}).get("source_unique")}
    dorig = collections.defaultdict(lambda: [0, 0])
    for b in den:
        o_ = origin_at(new.by_rva[b])
        dorig[o_][0] += 1
        dorig[o_][1] += int(b in right_b)
    fold_origin_counts(dorig, min_group)
    grp = lambda key: {g: dict(collections.Counter(r["loose"] for r in er if r[key] == g)) for g in sorted({r[key] for r in er})}
    return {"definition": "the strict grades, re-graded where the decorated name changed between the releases: "
                          "RIGHT_PAIR_LOOSE if the counterpart is the only older function with the same qualified name "
                          "(Class::Method, signature ignored) or the only one at the same source declaration (source "
                          "lines carried through the diff of the two source trees); AMBIGUOUS_LOOSE if it is one of "
                          "several candidates or the two loose identities disagree",
            "grades": dict(collections.Counter(r["loose"] for r in er)),
            "right_loose_by_identity": dict(collections.Counter(r["loose_by"] for r in er if r["loose"] == "RIGHT_PAIR_LOOSE")),
            "by_route": grp("route"), "by_evidence": grp("evidence"),
            "denominator": {"definition": "distinct function starts of the newer build with a counterpart under the strict "
                                          "identity or a unique loose one",
                            "functions": len(den), "of_these_paired_right": len(right_b & den),
                            "by_origin": {k: {"functions": x[0], "paired_right": x[1]} for k, x in sorted(dorig.items())}}}


def name_denominator(er, new, min_group):
    right = {r["address"] for r in er if str(r["grade"]).startswith("RIGHT")}
    d = collections.defaultdict(lambda: [0, 0])
    for a, recs in new.by_rva.items():
        o_ = origin_at(recs)
        d[o_][0] += 1
        d[o_][1] += int(a in right)
    fold_origin_counts(d, min_group)
    return {"definition": "distinct function start addresses of the build (each carries at least one PDB name); "
                          "named right = a graded function_name claim at that address with a RIGHT_* grade",
            "functions": len(new.by_rva), "of_these_named_right": len(right & set(new.by_rva)),
            "by_origin": {k: {"functions": x[0], "named_right": x[1]} for k, x in sorted(d.items())}}


def data_denominator(er, new, old, min_group):
    right = {r["address"] for r in er if r["grade"] in ("RIGHT_DATA_PAIR", "RIGHT_DATA_PAIR_FOLDED")}
    on = old.data()["names"]
    den = {b for b, ns in new.data()["at"].items() if ns & on}
    d = collections.defaultdict(lambda: [0, 0])
    for b in den:
        c_ = data_category(new.data()["at"][b])
        d[c_][0] += 1
        d[c_][1] += int(b in right)
    fold_origin_counts(d, min_group)
    return {"definition": "public data symbols of the newer build whose decorated name also names a public data symbol "
                          "of the older build (per category; file-local statics are not in the PDB's publics and not graded)",
            "symbols": len(den), "of_these_paired_right": len(right & den),
            "by_category": {k: {"symbols": x[0], "paired_right": x[1]} for k, x in sorted(d.items())}}


def dev_pair_allowed(old_hit, new_hit):
    try:
        allowed = {tuple(x) for x in json.loads(DEV_PAIRS_FILE.read_text(encoding="utf-8"))["pairs"]}
    except (OSError, ValueError, KeyError):
        allowed = set()
    return ("%s/%s" % old_hit[:2], "%s/%s" % new_hit[:2]) in allowed


def grade_file(path, min_group=MIN_GROUP, dev_detail=False):
    claims = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    shas = {c["binary_sha256"] for c in claims}
    if len(shas) != 1:
        raise SystemExit("a claims file must be about exactly one binary (found %d binary_sha256 values)" % len(shas))
    hit = find_build(next(iter(shas)))
    if not hit:
        raise SystemExit("no pilot build has that binary_sha256")
    release, config, tdir = hit
    pairs = [c for c in claims if c["kind"] in ("function_pair", "data_pair")]
    old_shas = {(c.get("attrs", {}).get("counterpart") or {}).get("binary_sha256") for c in pairs}
    if len(old_shas) > 1:
        raise SystemExit("all function_pair/data_pair claims of a file must name the same older binary (found %d)" % len(old_shas))
    old_hit = find_build(next(iter(old_shas))) if pairs else None
    if pairs and not old_hit:
        raise SystemExit("no pilot build has the counterpart binary_sha256")
    dev_ok = bool(dev_detail and old_hit and dev_pair_allowed(old_hit, hit))
    entry = log_consultation(path, claims, {"binary": "%s/%s" % (release, config),
                                            "counterpart": "%s/%s" % old_hit[:2] if old_hit else None,
                                            **({"dev_detail": "given" if dev_ok else "refused"} if dev_detail else {})})
    new = Side(tdir)
    by_rva = new.by_rva
    # vslot-shaped name claims go through the spike's grader unchanged (needs its meta layout)
    vslot = [c for c in claims if c["kind"] == "function_name" and "slot" in c.get("attrs", {}) and "class_rtti_name" in c.get("attrs", {})]
    vslot_ids = {id(c) for c in vslot}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ws = tdir / "grading" / stamp
    (ws / "claims").mkdir(parents=True, exist_ok=True)
    detail = []
    rows = []                                   # one per graded claim: kind, route, grade, origin, evidence, address

    def count(kind, route, grade, origin, evidence=None, address=None, **extra):
        rows.append({"kind": kind, "route": str(route), "grade": grade, "origin": origin, "evidence": evidence, "address": address, **extra})
    if vslot:
        (ws / "truth").mkdir(exist_ok=True)
        view, _ = make_gradeview(tdir) if not (tdir / "gradeview" / "truth" / "oracle_classes.json").is_file() else (tdir / "gradeview", None)
        for n in ("oracle_functions.json", "oracle_vtables.json", "oracle_classes.json"):
            shutil.copyfile(view / "truth" / n, ws / "truth" / n)
        with open(ws / "claims" / "claims.jsonl", "w", encoding="utf-8") as f:
            for c in vslot:
                f.write(json.dumps(c) + "\n")
        meta = {"job": {"release": release, "config": config}, "method": "submitted", "tool": None, "vslot_stubs_held_back": {},
                "vslot_stats": {}, "tool_stats": {}, "rtti": {}, "rtti_vtables": []}
        (ws / "claims" / "claims_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        grade_claims.process_cell(ws)
        g = json.loads((ws / "claims" / "grades.json").read_text(encoding="utf-8"))
        for x in g["claims"]:
            count("function_name", x["route"], x["grade"], origin_at(by_rva.get(x["address"], [])), address=x["address"])
        shutil.rmtree(ws / "truth")
    old = Side(old_hit[2]) if pairs else None
    ident = None
    in_pilot_tree = pairs and old_hit[2] == LAB / "truth" / old_hit[0] / old_hit[1] and tdir == LAB / "truth" / release / config
    if pairs and old_hit[0] != release and in_pilot_tree:   # identity_pilot reads the pilot's own truth tree only
        from bench.lab.openttd import identity_pilot  # noqa: E402  (truth side; built on first use and cached in truth/pairs/)
        ident = identity_pilot.load(old_hit[0], old_hit[1], release, config)
    for c in claims:
        a = c["address"]
        ent = new.entity(a)
        recs = by_rva.get(a, [])
        if c["kind"] == "function_start":
            grade = {"function_start": "RIGHT_FUNCTION_START", "thunk": "RIGHT_THUNK_START", "public_code": "RIGHT_PUBLIC_CODE_SYMBOL",
                     "inside_function": "WRONG_INSIDE_A_FUNCTION", "none": "UNGRADABLE_NOTHING_IN_ORACLE"}[ent]
            count("function_start", c["route"], grade, origin_at(recs))
            e = c.get("attrs", {}).get("extent_end")
            if e is not None and recs:
                ends = {r["pdb"]["rva"] + r["pdb"]["length"] for r in recs}
                eg = "EXTENT_END_EQUAL" if e in ends else ("EXTENT_END_EARLY" if e < min(ends) else "EXTENT_END_LATE")
                count("function_extent", c["route"], eg, origin_at(recs))
            detail.append({"claim": c, "entity": ent, "grade": grade})
        elif c["kind"] == "function_name" and id(c) not in vslot_ids:
            names = {r["name"] for r in recs}
            ch = {"entity": ent, "records_at_address": len(recs), "exact_name_at_address": c["value"] in names,
                  "loose_name_at_address": loose(c["value"]) in {loose(n) for n in names}}
            grade = grade_plain_name(ch)
            count("function_name", c["route"], grade, origin_at(recs), address=a)
            detail.append({"claim": c, "checks": ch, "grade": grade})
        elif c["kind"] == "function_pair":
            cp = c.get("attrs", {}).get("counterpart") or {}
            grade = grade_pair(new, old, a, cp.get("address"))
            lg, lby = grade_pair_loose(grade, ident, a, cp.get("address")) if ident is not None else (None, None)
            size = max((r["pdb"]["length"] for r in recs), default=None)
            count("function_pair", c["route"], grade, origin_at(recs), str(c.get("attrs", {}).get("evidence", "(none)")), a,
                  loose=lg, loose_by=lby, size=size_class(size))
            detail.append({"claim": c, "grade": grade, "loose": lg, "loose_by": lby})
        elif c["kind"] == "data_pair":
            cp = c.get("attrs", {}).get("counterpart") or {}
            grade = grade_data_pair(new, old, a, cp.get("address"))
            names = new.data()["at"].get(a, set())
            count("data_pair", c["route"], grade, data_category(names) if names else "not a data symbol",
                  str(c.get("attrs", {}).get("evidence", "(none)")), a)
            detail.append({"claim": c, "grade": grade})
        elif c["kind"] not in ("function_start", "function_name", "function_pair", "data_pair"):
            count(c["kind"], c["route"], "UNGRADABLE_UNKNOWN_KIND", "-")
    with open(ws / "detail.jsonl", "w", encoding="utf-8") as f:
        for d in detail:
            f.write(json.dumps(d) + "\n")
    origins = collections.Counter(origin_at(v) for v in by_rva.values())
    # Minimum group size.  route and evidence are chosen by the submitter, so a claim counts only if its
    # (kind, route) group and, for pairs, its (kind, evidence) group both hold >= min_group counted claims
    # (iterated: dropping claims can shrink another group).  Every reported number is computed over that
    # eligible set, so no small group can be recovered by subtracting shown groups from a total.
    eligible = list(rows)
    while True:
        rc = collections.Counter((r["kind"], r["route"]) for r in eligible)
        ec = collections.Counter((r["kind"], r["evidence"]) for r in eligible if r["evidence"] is not None)
        keep = [r for r in eligible if rc[(r["kind"], r["route"])] >= min_group
                and (r["evidence"] is None or ec[(r["kind"], r["evidence"])] >= min_group)]
        if len(keep) == len(eligible):
            break
        eligible = keep
    submitted = collections.Counter(r["kind"] for r in rows)
    kinds = {}
    for kind in sorted(submitted):
        er = [r for r in eligible if r["kind"] == kind]
        excluded = submitted[kind] - len(er)
        if not er:
            kinds[kind] = {"claims": submitted[kind], "graded": 0,
                           "note": "no route/evidence group reaches %d claims: nothing graded (minimum group size)" % min_group}
            continue
        grp = lambda key: {g: dict(collections.Counter(r["grade"] for r in er if r[key] == g)) for g in sorted({r[key] for r in er})}
        v = {"claims": submitted[kind], "graded": len(er),
             "not_graded_small_groups": excluded,
             "grades": dict(collections.Counter(r["grade"] for r in er)), "by_route": grp("route")}
        if kind in ("function_pair", "data_pair"):
            v["by_evidence"] = grp("evidence")
        oc = collections.Counter(r["origin"] for r in er)
        big = sorted(o for o, n in oc.items() if n >= min_group)
        rest = sum(n for o, n in oc.items() if n < min_group)
        if 0 < rest < min_group:
            v["by_origin"] = "withheld: the origin classes under %d claims (%d claims) would be derivable from the totals" % (min_group, rest)
        else:
            bo = {o: dict(collections.Counter(r["grade"] for r in er if r["origin"] == o)) for o in big}
            if rest:
                bo["other (origin classes under %d claims)" % min_group] = dict(collections.Counter(r["grade"] for r in er if oc[r["origin"]] < min_group))
            v["by_origin"] = bo
        if kind == "function_pair":
            right_b = {r["address"] for r in er if r["grade"] in ("RIGHT_PAIR", "RIGHT_PAIR_FOLDED")}
            den = {b for b, ks in new.keys_at.items() if ks & old.all_keys}
            den_origin = collections.defaultdict(lambda: [0, 0])
            for b in den:
                o_ = origin_at(by_rva[b])
                den_origin[o_][0] += 1
                den_origin[o_][1] += int(b in right_b)
            for k in [k for k, x in den_origin.items() if x[0] < min_group]:
                x = den_origin.pop(k)
                den_origin["other (origins under %d functions)" % min_group][0] += x[0]
                den_origin["other (origins under %d functions)" % min_group][1] += x[1]
            v["denominator"] = {
                "definition": "distinct function start addresses of the newer build whose pairing key (decorated name, else "
                              "qualified name) also occurs in the older build",
                "functions": len(den), "of_these_paired_right": len(right_b & den),
                "by_origin": {k: {"functions": x[0], "paired_right": x[1]} for k, x in sorted(den_origin.items())}}
        if kind == "function_pair" and ident is not None:
            v["loose"] = loose_block(er, ident, new, old, min_group)
        if kind == "function_name":
            v["denominator"] = name_denominator(er, new, min_group)
        if kind == "data_pair":
            v["denominator"] = data_denominator(er, new, old, min_group)
        kinds[kind] = v
    if dev_detail:
        kinds_dev = {}
        if not dev_ok:
            kinds_dev = "refused: %s -> %s is not a declared dev pair (truth/dev_pairs.json); dev detail is only given on pairs " \
                        "already used for tuning" % (("%s/%s" % old_hit[:2]) if old_hit else "-", "%s/%s" % (release, config))
        else:
            # every non-right pair claim, small groups included, as (route, evidence, grade, size class, origin) counts;
            # no addresses or names.  Size class is the newer function's length class (visible in .pdata anyway).
            for k in ("function_pair", "data_pair"):
                bad = collections.Counter((r["route"], r["evidence"], r["grade"], r.get("size", "-"), r["origin"])
                                          for r in rows if r["kind"] == k and r["grade"] not in RIGHT_PAIRS + ("RIGHT_DATA_PAIR", "RIGHT_DATA_PAIR_FOLDED"))
                if bad:
                    kinds_dev[k] = [{"route": a_, "evidence": b_, "grade": c_, "size_class": d_, "origin": e_, "claims": n}
                                    for (a_, b_, c_, d_, e_), n in sorted(bad.items(), key=lambda kv: (-kv[1], kv[0]))]
        summary_dev = kinds_dev
    summary = {"release": release, "config": config, "counterpart": ("%s/%s" % old_hit[:2]) if old_hit else None,
               "claims": len(claims), "minimum_group_size": min_group,
               "oracle_distinct_function_starts_by_origin": dict(origins), "kinds": kinds,
               "consultation_logged": {"file": str(ANALYST_LOG), "claims_file_sha256": entry["claims_file_sha256"]}}
    if dev_detail:
        summary["dev_detail"] = summary_dev
    (ws / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("--release", required=True)
    b.add_argument("--config", required=True)
    g = sub.add_parser("grade")
    g.add_argument("claims")
    g.add_argument("--json", action="store_true")
    g.add_argument("--dev-detail", action="store_true", help="on a declared dev pair only: counts of every non-right pair claim "
                   "by route, evidence, grade, size class and origin, small groups included (logged)")
    args = ap.parse_args(argv)
    if args.cmd == "baseline":
        baseline(args.release, args.config)
        return 0
    s = grade_file(args.claims, dev_detail=args.dev_detail)
    if args.json:
        print(json.dumps(s, indent=1))
        return 0
    print("build %s/%s%s, %d claims (minimum group size %d; consultation logged)" % (
        s["release"], s["config"], (", counterpart " + s["counterpart"]) if s["counterpart"] else "", s["claims"], s["minimum_group_size"]))
    for kind, v in s["kinds"].items():
        if "grades" not in v:
            print("%-16s %d claims: %s" % (kind, v["claims"], v["note"]))
            continue
        print("%-16s %d claims, %d graded (%d in groups under %d claims not graded): %s" % (
            kind, v["claims"], v["graded"], v["not_graded_small_groups"], s["minimum_group_size"], v["grades"]))
        for route, c in v["by_route"].items():
            print("    route %-30s %s" % (route, c))
        for ev, c in v.get("by_evidence", {}).items():
            print("    evidence %-27s %s" % (ev, c))
        if "denominator" in v:
            d = v["denominator"]
            if kind == "function_pair":
                print("    denominator: %d functions of the newer build have a name that occurs in the older one; %d of them paired right"
                      % (d["functions"], d["of_these_paired_right"]))
            elif kind == "function_name":
                print("    denominator: %d function starts; %d of them named right" % (d["functions"], d["of_these_named_right"]))
            elif kind == "data_pair":
                print("    denominator: %d data symbols of the newer build have a name that occurs in the older one; %d of them paired right"
                      % (d["symbols"], d["of_these_paired_right"]))
        if "loose" in v:
            lo = v["loose"]
            print("    loose identity (releases differ): %s; right by %s" % (lo["grades"], lo["right_loose_by_identity"]))
            print("    loose denominator: %d functions with a strict or unique loose counterpart; %d of them paired right"
                  % (lo["denominator"]["functions"], lo["denominator"]["of_these_paired_right"]))
    if "dev_detail" in s:
        dd = s["dev_detail"]
        if isinstance(dd, str):
            print("dev detail:", dd)
        else:
            for k, lst in dd.items():
                print("dev detail, %s: non-right claims by route / evidence / grade / size class / origin" % k)
                for x in lst:
                    print("    %4d  %s | %s | %s | %s | %s" % (x["claims"], x["route"], x["evidence"], x["grade"], x["size_class"], x["origin"]))
    print("per origin class: rerun with --json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
