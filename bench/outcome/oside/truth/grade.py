"""TRUTH SIDE. Effect sets of scripted actions, instrument coverage, and claim grades.

Effect set of one action instance (lockstep runs, game paused at both snapshots):
  E_i = symbolized bytes that differ between the instance's pre and post snapshots,
        minus every element that also differs across any `noop` control instance of the run
        (ambient: timers, frame counters, performance buffers, network/console buffers).
  heap bytes no pool or map array explains are named heap:?<word> and kept apart (UNRESOLVED).
Kinds: setting (G:_settings_*), global (other image globals), pool_object, map.

Coverage of an element by
  watcher: one of its changed bytes is in the change log of the instance's window
  save:    the instance's pre/post save diff has a field that joins it (join rules below)
Checks are written to truth/<build>/grading/<run>/checks.jsonl in the common record shape.
"""
from __future__ import annotations

import collections
import json
import re
from pathlib import Path

from .. import records as R
from .. import savediff, savefmt
from ..watcher import load_snapshot
from .symbolize import Truth, symbolized_diff

GAME_KINDS = ("setting", "global", "pool_object", "map")
CONTROL_KINDS = ("noop", "noop_gs", "noop_rcon")


def ambient_key(name: str) -> str:
    """Globals are ambient as a variable (ring buffers move through their indices); objects and tiles by name."""
    return strip_idx(name) if name.startswith("G:") else name

CHUNK_POOL = {"CITY": "Town", "SIGN": "Sign", "INDY": "Industry", "OBJS": "Object", "STNN": "BaseStation",
              "PLYR": "Company", "DEPT": "Depot", "GOAL": "Goal", "VEHS": "Vehicle", "ENGN": "Engine",
              "SUBS": "Subsidy", "CAPA": "CargoPacket", "ROAD": "RoadStop", "GRPS": "Group",
              "ERNW": "EngineRenew", "BKOR": "OrderBackup", "ORDL": "OrderList", "PSAC": "PersistentStorage",
              "LGRP": "LinkGraph", "LGRJ": "LinkGraphJob", "CAPY": "CargoPayment", "STPE": "StoryPageElement",
              "STPA": "StoryPage", "LEAE": "LeagueTableElement", "LEAT": "LeagueTable"}
# map arrays: chunk -> (array, field, bytes per tile); OpenTTD docs/savegame_format.md, checked by
# value equality over every tile in check_map_join()
CHUNK_MAP = {"MAPT": ("TileBase", "type", 1), "MAPH": ("TileBase", "height", 1), "MAPO": ("TileBase", "m1", 1),
             "MAP2": ("TileBase", "m2", 2), "M3LO": ("TileBase", "m3", 1), "M3HI": ("TileBase", "m4", 1),
             "MAP5": ("TileBase", "m5", 1), "MAPE": ("TileExtended", "m6", 1), "MAP7": ("TileExtended", "m7", 1),
             "MAP8": ("TileExtended", "m8", 2)}


def strip_idx(s: str) -> str:
    return re.sub(r"\[\d+\]", "", s)


def save_change_key(c: dict):
    """Truth-name prefix a save change corresponds to, or None if no join rule exists."""
    ch = c["chunk"]
    # chunk fields that store image globals (checked by value on lab saves, see report)
    if ch == "DATE" and c.get("kind") == "field":
        f = c["field"]
        if f == "pause_mode":
            return "G:_pause_mode", None
        if f.startswith("random_state"):
            return "G:_random.state", None
        return None
    if ch == "SRND" and "index" in c:
        # ScriptObject::random_states is an array of 8-byte Randomizer; the PDB type of the
        # container is not resolved to elements by the namer, so the join uses the byte offset
        return f"G:ScriptObject::random_states+{8 * c['index']}", "SRND"
    if ch == "PATS" and c.get("kind") == "field":
        return "G:_settings_game." + c["field"], None
    if ch in CHUNK_POOL and "index" in c:
        f = c.get("field")
        obj = f"P:{CHUNK_POOL[ch]}[{c['index']}]"
        return obj, (strip_idx(f) if f else None)
    if ch in CHUNK_MAP and "tile" in c:
        arr, field, _ = CHUNK_MAP[ch]
        return f"M:{arr}[{c['tile']}].{field}", None
    return None


def joins(c: dict, name: str) -> bool:
    k = save_change_key(c)
    if k is None:
        return False
    prefix, field = k
    if field == "SRND":
        if not name.startswith("G:ScriptObject::random_states+"):
            return False
        off = int(name.rsplit("+", 1)[1])
        base = int(prefix.rsplit("+", 1)[1])
        return base <= off < base + 8
    if field is None:
        return name == prefix or name.startswith(prefix + ".") or name.startswith(prefix + "[") or name.startswith(prefix + "+") or (
            prefix.startswith("P:") and name.startswith(prefix))
    if not name.startswith(prefix + "."):
        return False
    tf = strip_idx(name[len(prefix) + 1:]).split("+")[0]
    return tf == field or tf.startswith(field + ".") or field.startswith(tf + ".") or tf.split(".")[0] == field.split(".")[0]


class RunTruth:
    def __init__(self, truth: Truth, run_dir: Path):
        self.T = truth
        self.dir = Path(run_dir)
        self.recs = list(R.read(self.dir / "records.jsonl"))
        self.instances = self._instances()

    def _instances(self):
        begins, out = {}, []
        for r in self.recs:
            if r["rec"] == "mark" and r["kind"] == "step_begin":
                begins[r["seq"]] = r
            elif r["rec"] == "mark" and r["kind"] == "step_end" and r["evidence"]:
                b = begins.get(r["evidence"][0])
                if b and "kind" in b["attrs"]["spec"]:
                    st = b["attrs"]["step"]
                    out.append({"kind": b["attrs"]["spec"]["kind"], "rep": b["attrs"]["spec"].get("rep"),
                                "spec": b["attrs"]["spec"],
                                "step": st, "t_begin": b["t_ns"], "t_end": r["t_ns"], "begin_seq": b["seq"],
                                "ok": (r["attrs"].get("result") or {}).get("ok", 1)})
        return out

    def snap_pair(self, ins):
        a = self.dir / "watch" / f"snap_{ins['step']:03d}_pre.npz"
        b = self.dir / "watch" / f"snap_{ins['step']:03d}_post.npz"
        if not (a.exists() and b.exists()):
            return None
        return self.T.view(*load_snapshot(a)), self.T.view(*load_snapshot(b))

    def effects(self):
        diffs = {}
        for ins in self.instances:
            p = self.snap_pair(ins)
            if p:
                diffs[ins["begin_seq"]] = symbolized_diff(self.T, *p)
        ambient = set()
        for ins in self.instances:
            if ins["kind"] in CONTROL_KINDS and ins["begin_seq"] in diffs:
                ambient |= {ambient_key(n) for n in diffs[ins["begin_seq"]]}
        eff = {}
        for ins in self.instances:
            d = diffs.get(ins["begin_seq"])
            if d is None:
                continue
            e = {n: v for n, v in d.items() if ambient_key(n) not in ambient and v["kind"] in GAME_KINDS}
            unres = {n: v for n, v in d.items() if ambient_key(n) not in ambient and v["kind"] == "heap_unresolved"}
            eff[ins["begin_seq"]] = {"effects": e, "unresolved": unres, "all": d}
        self.ambient = ambient
        self.eff = eff
        return eff

    def save_diff(self, ins):
        pre = self.dir / "saves" / f"{ins['kind']}_{ins['rep']}_pre.sav"
        post = self.dir / "saves" / f"{ins['kind']}_{ins['rep']}_post.sav"
        if not (pre.exists() and post.exists()):
            return None
        return savediff.diff(savefmt.parse(pre), savefmt.parse(post))


def watcher_bytes(rd, ins_seq: int, L_ns: int):
    """Changed byte addresses in the analyst's window for an instance (reads the change log)."""
    w = next(i for i in rd.instances if i["begin_seq"] == ins_seq)
    pl = rd.changed_places(rd.window_samples(w["t_begin"], w["t_begin"] + L_ns))
    out = set()
    for p, e in pl.items():
        out |= e["bytes"]
    return out


def coverage(rt: RunTruth, rd, L_ns: int):
    """Per instance and element: seen by watcher, seen by save. Plus save-only changes."""
    rows, save_only = [], []
    noop_save_keys = set()
    for ins in rt.instances:
        if ins["kind"] in CONTROL_KINDS:
            for c in rt.save_diff(ins) or []:
                noop_save_keys.add((c["chunk"], c.get("field") or c.get("kind")))
    for ins in rt.instances:
        if ins["kind"] in CONTROL_KINDS or ins["begin_seq"] not in rt.eff:
            continue
        E = rt.eff[ins["begin_seq"]]["effects"]
        wb = watcher_bytes(rd, ins["begin_seq"], L_ns)
        sd = rt.save_diff(ins) or []
        joined = set()
        for name, e in E.items():
            seen_w = any(a in wb for a in e["addrs"])
            js = [c for c in sd if joins(c, name)]
            if js:
                joined.update(id(c) for c in js)
            rows.append({"seq": ins["begin_seq"], "kind_action": ins["kind"], "rep": ins["rep"], "element": name,
                         "kind": e["kind"], "bytes": e["bytes"], "watcher": seen_w, "save": bool(js)})
        for c in sd:
            if id(c) not in joined and (c["chunk"], c.get("field") or c.get("kind")) not in noop_save_keys:
                save_only.append({"seq": ins["begin_seq"], "kind_action": ins["kind"], "rep": ins["rep"], **{k: c.get(k) for k in ("chunk", "index", "field", "kind", "tile", "old", "new")}})
    return rows, save_only


def grade_claims(rt: RunTruth, claims_path: Path, rd=None, L_ns=None):
    """Grade every claim against the effect sets of the instances it rests on."""
    seq_by_begin = {i["begin_seq"]: i for i in rt.instances}
    out = []
    for c in R.read(claims_path):
        if c["rec"] != "claim":
            continue
        inst = [e["seq"] for e in c["evidence"] if isinstance(e, dict)]
        loc = c["locator"]
        rights, cats = [], collections.Counter()
        for s in inst:
            ef = rt.eff.get(s)
            if ef is None:
                continue
            # the bytes this place changed in this instance's window (analyst evidence, recomputed)
            if rd is not None:
                w = next(i for i in rd.instances if i["begin_seq"] == s)
                pl = rd.changed_places(rd.window_samples(w["t_begin"], w["t_begin"] + L_ns))
                key = ("image", loc["cell_rva"]) if loc["space"] == "image" else ("heap", loc["addr"])
                bytes_ = pl.get(key, {}).get("bytes", set())
            else:
                bytes_ = set(c["attrs"]["changed_bytes"])
            names = set()
            addr_name = ef.get("_addr_name")
            if addr_name is None:
                addr_name = ef["_addr_name"] = {a: n for n, e in ef["all"].items() for a in e["addrs"]}
            for b in bytes_:
                names.add(addr_name.get(b, "<not in snapshot diff>"))
            eff_hit = any(n in ef["effects"] for n in names)
            rights.append(eff_hit)
            for n in names:
                if n in ef["effects"]:
                    cats["effect"] += 1
                elif ambient_key(n) in rt.ambient:
                    cats["ambient"] += 1
                elif n == "<not in snapshot diff>":
                    cats["transient_or_outside"] += 1
                elif n in ef["unresolved"]:
                    cats["unresolved"] += 1
                else:
                    cats["other"] += 1
        if rights and all(rights):
            g = "RIGHT"
        elif any(rights):
            g = "PARTLY_RIGHT"
        elif cats.get("unresolved") and not cats.get("ambient") and not cats.get("other"):
            g = "UNGRADED"
        else:
            g = "BYSTANDER"
        out.append({"claim_seq": c["seq"], "action": c["value"]["action"], "route": c["route"], "grade": g,
                    "space": loc["space"], "n": c["attrs"]["n"], "k": c["attrs"]["k"], "categories": dict(cats)})
    return out


# ---------------------------------------------------------------- live runs
def element_class(name: str) -> str:
    """Instance-free class of a truth element: indices of objects and tiles replaced by [*]."""
    if name.startswith("G:"):
        return strip_idx(name)
    head, _, rest = name.partition("].")
    return re.sub(r"\[\d+$", "[*", head) + "]." + strip_idx(rest)


def effect_classes(rt: "RunTruth"):
    """From an exact (lockstep) run: the classes of elements each action kind changes."""
    out = collections.defaultdict(set)
    for ins in rt.instances:
        e = rt.eff.get(ins["begin_seq"])
        if e and ins["kind"] not in CONTROL_KINDS:
            out[ins["kind"]] |= {element_class(n) for n in e["effects"]}
    return out


def _obj_index(name: str):
    m = re.match(r"^[PM]:[^\[]+\[(\d+)\]", name)
    return int(m.group(1)) if m else None


def target_filter(kind: str, spec: dict, name: str, new_objects: set, map_x: int = 256) -> bool:
    """Instance-specific part of the predicate: is this object/tile the one the action addressed?"""
    if name.startswith("G:"):
        return True
    idx = _obj_index(name)
    if kind in ("town_growth", "town_text"):
        return name.startswith(f"P:Town[{spec.get('town')}]")
    if kind == "sign":
        return name.startswith("P:Sign[") and name.split("]")[0] + "]" in new_objects
    if kind == "found_town":
        if name.startswith("P:"):
            return name.split("]")[0] + "]" in new_objects
        if name.startswith("M:") and idx is not None:
            x, y = idx % map_x, idx // map_x
            return abs(x - spec["x"]) + abs(y - spec["y"]) <= 16
    return False


def predicate_effects(rt_classes, kind, spec, diff: dict, pre_objs: set, post_objs: set):
    new_objects = post_objs - pre_objs
    cls = rt_classes.get(kind, set())
    return {n: v for n, v in diff.items() if v["kind"] in GAME_KINDS and element_class(n) in cls
            and target_filter(kind, spec, n, new_objects)}


def object_names(truth, mv):
    return {o[2] for o in truth.heap_objects(mv)}


def grade_save_claims(rt: "RunTruth", claims_path: Path):
    """A save claim is RIGHT for an instance when one of its changes joins an effect element of
    that instance; BYSTANDER when its changes join only non-effect state; UNGRADED (save-only)
    when no join rule reaches it."""
    out = []
    for c in R.read(claims_path):
        if c["rec"] != "claim":
            continue
        inst = [e["seq"] for e in c["evidence"] if isinstance(e, dict)]
        rights, joinable = [], False
        for s in inst:
            ef = rt.eff.get(s)
            if ef is None:
                continue
            ch = c["attrs"]["changes"]
            hit = False
            for x in ch:
                if save_change_key(x) is not None:
                    joinable = True
                    if any(joins(x, n) for n in ef["effects"]):
                        hit = True
                        break
            rights.append(hit)
        if rights and all(rights):
            g = "RIGHT"
        elif any(rights):
            g = "PARTLY_RIGHT"
        elif not joinable:
            g = "UNGRADED"
        else:
            g = "BYSTANDER"
        out.append({"claim_seq": c["seq"], "action": c["value"]["action"], "grade": g, "space": "save",
                    "key": c["locator"]["key"], "n": c["attrs"]["n"], "k": c["attrs"]["k"]})
    return out
