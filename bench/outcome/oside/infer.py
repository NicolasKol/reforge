"""Analyst-side inference: "this place is what the action changed", from marks and instruments.

Inputs (all analyst-visible): records.jsonl (marks the runner wrote), watch/ (change log,
samples, region classes), varmap.json (cells of the stripped executable), saves/.
No symbols, no PDB, no truth files.

Windows. An action instance i has a begin mark b_i (just before it was sent). Its window is
the samples whose read started in (b_i, b_i + L]; L is the same for actions and controls.
Control windows are the same construction at `noop` marks (a marked moment with no action).

Places. A changed word is named
  image:  ("image", cell_rva)   cell = greatest code-referenced address <= rva (varmap.py)
  heap:   ("heap", word_addr)   run-local (heap addresses differ between runs)
  other:  ("stack",) ("mod", name) are reported but never claimed (OS facts: scratch / not the program)

Labels (computed, never judged), for an action kind with n instances used and k control windows:
  SPECIFIC     changed in all n action windows and in none of the k control windows
  AMBIENT      changed in at least one control window
  PARTIAL      changed in some but not all action windows, in no control window
A claim "kind K changed place X" is written for every SPECIFIC place (rule "all_n_no_ctrl").
"""
from __future__ import annotations

import bisect
import collections
import json
from pathlib import Path

import numpy as np

from . import records as R
from .varmap import CellMap
from .watcher import read_changes


class RunData:
    def __init__(self, run_dir: Path, varmap: dict):
        self.dir = Path(run_dir)
        self.recs = list(R.read(self.dir / "records.jsonl"))
        self.sha = self.recs[0]["binary_sha256"]
        self.run_id = self.recs[0]["run_id"]
        self.cm = CellMap(varmap)
        self.samples = [json.loads(l) for l in open(self.dir / "watch" / "samples.jsonl") if '"t_start_ns"' in l]
        self.s_start = np.array([s["t_start_ns"] for s in self.samples], dtype=np.int64)
        self.s_no = np.array([s["sample"] for s in self.samples], dtype=np.int64)
        self.s_end = np.array([s["t_end_ns"] for s in self.samples], dtype=np.int64)
        # region classes over time (the watcher logs the map whenever it changes)
        self.region_maps = [json.loads(l) for l in open(self.dir / "watch" / "regions.jsonl")]
        self.interval_ms = next((r["attrs"]["interval_ms"] for r in self.recs if r["kind"] == "watcher_start"), None)
        # change log grouped by sample
        self.by_sample = collections.defaultdict(list)
        for t, s, base, off, old, new in read_changes(self.dir / "watch" / "watch.bin"):
            self.by_sample[s].append((base, off, old, new))
        self.instances = self._instances()

    def region_info(self, sample: int):
        m = self.region_maps[0]
        for rm in self.region_maps:
            if rm["sample"] <= sample:
                m = rm
        return {r["base"]: r for r in m["regions"]}

    def _instances(self):
        """Action instances from the marks: (kind, rep, t_begin, t_end, spec)."""
        out, begins = [], {}
        for r in self.recs:
            if r["rec"] != "mark":
                continue
            if r["kind"] == "step_begin":
                begins[r["seq"]] = r
            elif r["kind"] == "step_end" and r["evidence"]:
                b = begins.get(r["evidence"][0])
                spec = b["attrs"]["spec"] if b else {}
                if "kind" in spec:
                    out.append({"kind": spec["kind"], "rep": spec.get("rep"), "t_begin": b["t_ns"], "t_end": r["t_ns"],
                                "spec": spec, "result": r["attrs"].get("result"), "begin_seq": b["seq"], "end_seq": r["seq"]})
        return out

    def window_samples(self, t_from: int, t_to: int):
        """Samples that can hold changes made in (t_from, t_to]: a read takes ~6 ms, so a sample
        whose read started just before t_from but ended after it may already show the change.
        Edge rule: read ended after t_from and started no later than t_to."""
        i = bisect.bisect_right(self.s_end, t_from)
        j = bisect.bisect_right(self.s_start, t_to)
        return [int(x) for x in self.s_no[i:j]]

    def changed_places(self, samples):
        """{place: {"bytes": set(abs addr), "values": [(old,new)]}} over the given samples (memoized)."""
        key = tuple(samples)
        cache = self.__dict__.setdefault("_cp_cache", {})
        if key in cache:
            return cache[key]
        out = cache[key] = {}
        for s in samples:
            regs = self.region_info(s)
            for base, off, old, new in self.by_sample.get(s, []):
                reg = regs.get(base)
                cls = reg["cls"] if reg else "?"
                x = old ^ new
                for o, xv, ov, nv in zip(off.tolist(), x.tolist(), old.tolist(), new.tolist()):
                    addr = base + o
                    if cls == "image" and reg.get("module") == "target.exe":
                        rva = addr - reg["module_base"]
                        cell, _ = self.cm.cell_of(rva + _first_changed_byte(xv))
                        place = ("image", cell if cell is not None else rva)
                    elif cls == "image":
                        place = ("mod", reg.get("module"))
                    elif cls == "stack":
                        place = ("stack",)
                    else:
                        place = ("heap", addr)
                    e = out.setdefault(place, {"bytes": set(), "values": []})
                    for b in range(8):
                        if (xv >> (8 * b)) & 0xFF:
                            e["bytes"].add(addr + b)
                    e["values"].append((ov, nv))
        return out


def _first_changed_byte(x: int) -> int:
    for b in range(8):
        if (x >> (8 * b)) & 0xFF:
            return b
    return 0


CLAIMABLE = ("image", "heap")


def locator(place):
    if place[0] == "image":
        return {"space": "image", "module": "target.exe", "cell_rva": place[1]}, place[1]
    if place[0] == "heap":
        return {"space": "heap", "addr": place[1]}, None
    if place[0] == "mod":
        return {"space": "module", "module": place[1]}, None
    return {"space": place[0]}, None


def window_sets(rd: RunData, L_ns: int):
    """Changed places per instance window (actions and noop controls alike)."""
    out = []
    for ins in rd.instances:
        smp = rd.window_samples(ins["t_begin"], ins["t_begin"] + L_ns)
        out.append(dict(ins, samples=smp, places=rd.changed_places(smp)))
    return out


def label_places(action_wins, ctrl_wins):
    n, k = len(action_wins), len(ctrl_wins)
    hits = collections.Counter()
    for w in action_wins:
        for p in w["places"]:
            hits[p] += 1
    chits = collections.Counter()
    for w in ctrl_wins:
        for p in w["places"]:
            chits[p] += 1
    labels = {}
    for p, h in hits.items():
        c = chits.get(p, 0)
        if c > 0:
            lab = "AMBIENT"
        elif h == n:
            lab = "SPECIFIC"
        else:
            lab = "PARTIAL"
        labels[p] = {"label": lab, "hits": h, "n": n, "ctrl_hits": c, "k": k}
    return labels


CONTROL_KINDS = ("noop", "noop_gs", "noop_rcon")


def analyse(rd: RunData, L_ns: int, out_path: Path, kinds=None, n_used=None, k_used=None, rule_tag="",
            control_kinds=CONTROL_KINDS, wins=None, instance_offset=0):
    """Write claims (SPECIFIC places) for each action kind.
    n_used: how many instances of the kind (from instance_offset); k_used: how many control windows."""
    log = R.RecordLog(out_path, rd.run_id, rd.sha, 0)
    wins = wins if wins is not None else window_sets(rd, L_ns)
    ctrl = [w for w in wins if w["kind"] in control_kinds]
    if k_used is not None:
        ctrl = ctrl[:k_used]
    kinds = kinds or sorted({w["kind"] for w in wins if w["kind"] not in CONTROL_KINDS})
    claims = []
    for kind in kinds:
        aw = [w for w in wins if w["kind"] == kind]
        if n_used is not None:
            aw = aw[instance_offset:instance_offset + n_used]
        if not aw:
            continue
        labels = label_places(aw, ctrl)
        for p, lab in labels.items():
            if lab["label"] != "SPECIFIC" or p[0] not in CLAIMABLE:
                continue
            loc, addr = locator(p)
            ev_windows = [[w["t_begin"], w["t_begin"] + L_ns] for w in aw]
            seq = log.write("claim", "action_changes_place", t_ns=aw[-1]["t_begin"], address=addr, locator=loc,
                            value={"action": kind}, route=f"infer:v1{rule_tag}", window=None,
                            evidence=[{"file": "records.jsonl", "seq": w["begin_seq"]} for w in aw],
                            attrs={"label": lab["label"], "hits": lab["hits"], "n": lab["n"],
                                   "ctrl_hits": lab["ctrl_hits"], "k": lab["k"], "L_ns": L_ns,
                                   "windows": ev_windows,
                                   "changed_bytes": sorted(set().union(*[w["places"][p]["bytes"] for w in aw if p in w["places"]]))[:64]})
            claims.append(seq)
    log.close()
    return {"claims": len(claims), "windows": len(wins), "controls": len(ctrl)}


# ---------------------------------------------------------------- save comparison
def save_places(diff_rows, generalise: bool):
    """Places in a save diff. Per instance: (chunk, index, field); generalised over instances:
    (chunk, field) with the element index dropped (new objects get new indices)."""
    out = {}
    for c in diff_rows:
        f = c.get("field") or c.get("kind")
        if generalise:
            key = ("save", c["chunk"], f)
        else:
            key = ("save", c["chunk"], c.get("index", c.get("tile")), f)
        out.setdefault(key, []).append(c)
    return out


def analyse_saves(rd: RunData, out_path: Path, kinds=None, n_used=None, k_used=None, control_kinds=CONTROL_KINDS,
                  instance_offset=0, generalise=None, rule_tag=""):
    from . import savediff, savefmt
    log = R.RecordLog(out_path, rd.run_id, rd.sha, 0)
    cache = rd.__dict__.setdefault("_save_cache", {})

    def diff_of(ins):
        key = (ins["kind"], ins["rep"])
        if key not in cache:
            a = rd.dir / "saves" / f"{ins['kind']}_{ins['rep']}_pre.sav"
            b = rd.dir / "saves" / f"{ins['kind']}_{ins['rep']}_post.sav"
            cache[key] = savediff.diff(savefmt.parse(a), savefmt.parse(b)) if a.exists() and b.exists() else None
        return cache[key]
    ctrl = [i for i in rd.instances if i["kind"] in control_kinds]
    if k_used is not None:
        ctrl = ctrl[:k_used]
    kinds = kinds or sorted({i["kind"] for i in rd.instances if i["kind"] not in CONTROL_KINDS})
    gen = (n_used or 5) > 1 if generalise is None else generalise
    n_claims = 0
    for kind in kinds:
        aw = [i for i in rd.instances if i["kind"] == kind and diff_of(i) is not None]
        if n_used is not None:
            aw = aw[instance_offset:instance_offset + n_used]
        if not aw:
            continue
        hits, chits = collections.Counter(), collections.Counter()
        per = {}
        for i in aw:
            pl = save_places(diff_of(i), gen)
            per[i["begin_seq"]] = pl
            for p in pl:
                hits[p] += 1
        for i in ctrl:
            d = diff_of(i)
            for p in save_places(d or [], gen):
                chits[p] += 1
        for p, h in hits.items():
            if h == len(aw) and chits.get(p, 0) == 0:
                rows = [c for i in aw for c in per[i["begin_seq"]].get(p, [])]
                log.write("claim", "action_changes_place", t_ns=aw[-1]["t_begin"], locator={"space": "save", "key": list(p[1:])},
                          value={"action": kind}, route=f"infer:save:v1{rule_tag}",
                          evidence=[{"file": "records.jsonl", "seq": i["begin_seq"]} for i in aw],
                          attrs={"label": "SPECIFIC", "hits": h, "n": len(aw), "ctrl_hits": 0, "k": len(ctrl),
                                 "changes": [{k: c.get(k) for k in ("chunk", "index", "field", "kind", "tile", "byte")} for c in rows][:200]})
                n_claims += 1
    log.close()
    return n_claims


def coarsen(rd: RunData, m: int) -> RunData:
    """The same run as a watcher with an m-times longer interval would have recorded it:
    consecutive groups of m samples merge, a word counts as changed only if its value at the end
    of the group differs from its value at the start (changes that revert inside are lost)."""
    import copy
    new = copy.copy(rd)
    new.__dict__.pop("_cp_cache", None)
    groups = collections.defaultdict(list)
    for idx, s in enumerate(rd.s_no.tolist()):
        groups[idx // m].append(s)
    by = {}
    s_start, s_no, s_end = [], [], []
    reverted = changed_words = 0
    for g, members in sorted(groups.items()):
        state = {}
        for s in members:
            for base, off, old, new_ in rd.by_sample.get(s, []):
                for o, ov, nv in zip(off.tolist(), old.tolist(), new_.tolist()):
                    k = (base, o)
                    if k in state:
                        state[k][1] = nv
                    else:
                        state[k] = [ov, nv]
        per_base = collections.defaultdict(list)
        for (base, o), (ov, nv) in state.items():
            if ov != nv:
                per_base[base].append((o, ov, nv))
            else:
                reverted += 1          # changed inside the group and back: invisible to the coarse watcher
        changed_words += len(state)
        last = members[-1]
        by[last] = [(b, np.array([x[0] for x in v], np.uint32), np.array([x[1] for x in v], np.uint64),
                     np.array([x[2] for x in v], np.uint64)) for b, v in per_base.items()]
        s_no.append(last)
        s_start.append(int(rd.s_start[np.searchsorted(rd.s_no, last)]))   # a coarse sampler reads at the group's end
        s_end.append(int(rd.s_end[np.searchsorted(rd.s_no, last)]))
    new.by_sample = by
    new.s_start = np.array(s_start, np.int64)
    new.s_no = np.array(s_no, np.int64)
    new.s_end = np.array(s_end, np.int64)
    new.interval_ms = (rd.interval_ms or 0) * m
    new.revert_stats = {"words_changed_in_groups": changed_words, "reverted_within_group": reverted}
    return new


def find_setting_cell(rd: RunData, kind: str, L_ns: int):
    """Analyst rule for the intervention: the image cell that is SPECIFIC for a console setting
    change (all instances, no control window) and whose byte equals the requested value after
    every instance. Returns (cell_rva, byte_rva, evidence) or None."""
    wins = window_sets(rd, L_ns)
    aw = [w for w in wins if w["kind"] == kind]
    ctrl = [w for w in wins if w["kind"] in CONTROL_KINDS]
    labels = label_places(aw, ctrl)
    for p, lab in sorted(labels.items(), key=lambda x: str(x[0])):
        if p[0] != "image" or lab["label"] != "SPECIFIC":
            continue
        ok = True
        byte_rva = None
        for w in aw:
            req = int(w["spec"]["cmd"].split()[-1])
            e = w["places"][p]
            reg_base = None
            hit = False
            for a in e["bytes"]:
                for base, reg in rd.region_info(w["samples"][-1]).items():
                    if reg.get("module") == "target.exe" and base <= a < base + reg["size"]:
                        reg_base = reg["module_base"]
                last_new = e["values"][-1][1]
                # which byte of the word: the analyst checks every changed byte against the request
                for b in range(8):
                    if ((last_new >> (8 * b)) & 0xFF) == req and reg_base is not None:
                        rva = a - reg_base
                        if (rva & ~7) + b == rva:
                            hit, byte_rva = True, rva
            ok &= hit
        if ok:
            return p[1], byte_rva, {"instances": len(aw), "controls": len(ctrl)}
    return None
