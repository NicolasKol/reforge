"""Per-tier complexity of one stage-5 run, streamed one view at a time.

What is counted
---------------
- A row belongs to the tier in its ``confidence_tier`` field; "" (no tier) is kept as the group ``none`` for
  reference, it is not a tier.
- Only rows with a Ghidra function enter a distribution.  Rows without one carry ``bb_count: null`` and
  ``cyclomatic: 0``; that 0 is a placeholder, not a measurement.  They are counted per group as
  ``n_dropped_no_ghidra`` and never added.  A tiered row without a Ghidra function is reported in
  ``tiered_without_ghidra`` (BRONZE needs an address join, so it should be 0).
- A metric that is null on a row that has a Ghidra function is skipped for that metric only and counted in
  ``n_metric_null``.
- ``stub_share``: the share of kept rows with ``cyclomatic == 1`` (the lab paper's stub measure).
- Splits of each tier: ``targets`` / ``non_targets`` (``is_non_target``), and, when the stage folder has
  ``tiers_tagged.jsonl.gz``, ``by_origin`` and ``by_flag`` (folded, funclet, plain = neither; a row both
  folded and a funclet is counted under both).
- Quantiles are exact, by linear interpolation between order statistics (the pandas / numpy default), so a
  median here equals ``Series.median()``.

Memory: each distribution is a Counter of integer values, so a view of any size needs a few hundred
Counters.  Rows are read line by line from the gz file; nothing holds a whole view.  The tag file is read in
step with the view when its rows come in the same order (checked on every row by ``dwarf_function_id``);
otherwise a compact id -> tag map is built for that view.

Outputs carry aggregates only: no function names, ids or addresses.
"""
from __future__ import annotations

import bisect
import gzip
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Iterable, Iterator

TIERS = ("GOLD", "SILVER", "BRONZE")
GROUPS = TIERS + ("none",)               # "none": rows without a tier, for reference only
METRICS = ("cyclomatic", "bb_count", "loc_decompiled")
DEFAULT_VIEWS = ("final_full", "final_selection", "as_written")
QUANTILES = (("p25", 0.25), ("median", 0.5), ("p75", 0.75), ("p90", 0.9))
JOINED = "joined_functions.jsonl.gz"
TAGS = "tiers_tagged.jsonl.gz"
VERSION = "1"


# --------------------------------------------------------------------------------------------- distributions
def quantile(sorted_items: list[tuple[int, int]], cum: list[int], q: float):
    """Quantile q of a distribution given as sorted (value, count) pairs and their running counts."""
    n = cum[-1]
    h = (n - 1) * q
    lo, frac = int(h), h - int(h)

    def at(rank):                     # value of the rank-th smallest observation, 0-based
        return sorted_items[bisect.bisect_right(cum, rank)][0]

    v = at(lo)
    if frac:
        v = v + (at(lo + 1) - v) * frac
    return v


class Dist:
    """Exact distribution of integer observations, kept as value -> count."""

    __slots__ = ("c",)

    def __init__(self):
        self.c = Counter()

    def add(self, v):
        self.c[v] += 1

    def __len__(self):
        return sum(self.c.values())

    def summary(self) -> dict:
        n = len(self)
        if not n:
            return {"n": 0, "min": None, "p25": None, "median": None, "p75": None, "p90": None, "max": None,
                    "mean": None}
        items = sorted(self.c.items())
        cum, run = [], 0
        for _, k in items:
            run += k
            cum.append(run)
        out = {"n": n, "min": items[0][0]}
        for name, q in QUANTILES:
            out[name] = _num(quantile(items, cum, q))
        out["max"] = items[-1][0]
        out["mean"] = round(sum(v * k for v, k in items) / n, 3)
        return out


def _num(v):
    return int(v) if float(v).is_integer() else round(float(v), 3)


# --------------------------------------------------------------------------------------------- groups
class Block:
    """One group of rows: counts, drops and one Dist per metric."""

    __slots__ = ("n_rows", "n_dropped", "dropped_cyclo_nonzero", "n_metric_null", "n_stub", "n_folded",
                 "n_funclet", "dists")

    def __init__(self):
        self.n_rows = self.n_dropped = self.dropped_cyclo_nonzero = 0
        self.n_stub = self.n_folded = self.n_funclet = 0
        self.n_metric_null = Counter()
        self.dists = {m: Dist() for m in METRICS}

    def add(self, row: dict, tag: tuple | None):
        self.n_rows += 1
        if tag is not None:
            self.n_folded += tag[1]
            self.n_funclet += tag[2]
        if row.get("bb_count") is None:
            self.n_dropped += 1
            if row.get("cyclomatic") not in (0, None):
                self.dropped_cyclo_nonzero += 1
            return
        for m in METRICS:
            v = row.get(m)
            if v is None:
                self.n_metric_null[m] += 1
            else:
                self.dists[m].add(v)
        if row.get("cyclomatic") == 1:
            self.n_stub += 1

    def summary(self) -> dict:
        kept = self.n_rows - self.n_dropped
        out = {"n_rows": self.n_rows, "n": kept, "n_dropped_no_ghidra": self.n_dropped}
        if self.dropped_cyclo_nonzero:
            out["n_dropped_with_nonzero_cyclomatic"] = self.dropped_cyclo_nonzero
        if self.n_metric_null:
            out["n_metric_null"] = dict(self.n_metric_null)
        out["n_stub"] = self.n_stub
        out["stub_share"] = round(self.n_stub / kept, 4) if kept else None
        out["n_folded"] = self.n_folded
        out["n_funclet"] = self.n_funclet
        for m in METRICS:
            out[m] = self.dists[m].summary()
        return out


class TierGroup:
    """All splits of one tier."""

    def __init__(self, with_tags: bool):
        self.all = Block()
        self.target = {"targets": Block(), "non_targets": Block()}
        self.origin: dict[str, Block] | None = {} if with_tags else None
        self.flag: dict[str, Block] | None = {"folded": Block(), "funclet": Block(), "plain": Block()} \
            if with_tags else None

    def add(self, row: dict, tag: tuple | None):
        self.all.add(row, tag)
        self.target["non_targets" if row.get("is_non_target") else "targets"].add(row, tag)
        if tag is not None and self.origin is not None:
            origin, folded, funclet = tag
            self.origin.setdefault(origin, Block()).add(row, tag)
            if folded:
                self.flag["folded"].add(row, tag)
            if funclet:
                self.flag["funclet"].add(row, tag)
            if not folded and not funclet:
                self.flag["plain"].add(row, tag)

    def summary(self) -> dict:
        out = {"all": self.all.summary(), **{k: b.summary() for k, b in self.target.items()}}
        if self.origin is not None:
            out["by_origin"] = {k: self.origin[k].summary() for k in sorted(self.origin)}
            out["by_flag"] = {k: b.summary() for k, b in self.flag.items()}
        return out


# --------------------------------------------------------------------------------------------- reading
def iter_jsonl_gz(path: Path) -> Iterator[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def _tag_of(t: dict, view: str) -> tuple[tuple, str | None]:
    v = t.get(view)
    tier = v.get("tier") if isinstance(v, dict) else None
    return (t.get("origin") or "(unknown)", bool(t.get("folded")), bool(t.get("is_funclet"))), tier


class TagOrderMismatch(Exception):
    pass


def summarise_view(joined: Path, view: str, tags: Path | None = None) -> dict:
    """Summary of one view's joined rows; tags (tiers_tagged.jsonl.gz) adds the origin and flag splits."""
    try:
        return _summarise(joined, view, tags, by_lookup=False)
    except TagOrderMismatch:
        return _summarise(joined, view, tags, by_lookup=True)


def _summarise(joined: Path, view: str, tags: Path | None, by_lookup: bool) -> dict:
    groups = {g: TierGroup(tags is not None) for g in GROUPS}
    tier_counts = Counter()
    unknown_tiers = Counter()
    disagree = 0
    lookup = None
    tag_iter: Iterator[dict] | None = None
    if tags is not None:
        if by_lookup:
            lookup = {t["dwarf_function_id"]: _tag_of(t, view) for t in iter_jsonl_gz(tags)}
        else:
            tag_iter = iter_jsonl_gz(tags)
    missing_tag = 0
    n = 0
    for row in iter_jsonl_gz(joined):
        n += 1
        tier = row.get("confidence_tier") or ""
        tag = tag_tier = None
        if tag_iter is not None:
            t = next(tag_iter, None)
            if t is None or t.get("dwarf_function_id") != row.get("dwarf_function_id"):
                raise TagOrderMismatch
            tag, tag_tier = _tag_of(t, view)
        elif lookup is not None:
            hit = lookup.get(row.get("dwarf_function_id"))
            if hit is None:
                missing_tag += 1
            else:
                tag, tag_tier = hit
        if tag_tier is not None and (tag_tier or "") != tier:
            disagree += 1
        g = tier if tier in TIERS else "none"
        if tier and tier not in TIERS:
            unknown_tiers[tier] += 1
        tier_counts[tier or "none"] += 1
        groups[g].add(row, tag)
    if tag_iter is not None and next(tag_iter, None) is not None:
        raise TagOrderMismatch
    out = {
        "rows": n,
        "tier_counts": {g: tier_counts.get(g, 0) for g in GROUPS},
        "tiered_without_ghidra": {t: groups[t].all.n_dropped for t in TIERS},
    }
    if unknown_tiers:
        out["unknown_tiers_counted_as_none"] = dict(unknown_tiers)
    if tags is not None:
        out["tag_join"] = "id lookup" if by_lookup else "row order"
        out["tag_tier_disagreements"] = disagree
        if missing_tag:
            out["rows_without_tag"] = missing_tag
    out["groups"] = {g: groups[g].summary() for g in GROUPS}
    return out


# --------------------------------------------------------------------------------------------- one run
_STAGE5 = re.compile(r"^stage5(?:_v(\d+))?$")


def find_stage5(run_dir: Path) -> Path:
    """The run's stage-5 folder: the highest stage5_v<N> holding a join/ folder, else stage5."""
    best = None
    for p in run_dir.iterdir():
        m = _STAGE5.match(p.name)
        if m and p.is_dir() and (p / "join").is_dir():
            rank = int(m.group(1) or 0)
            if best is None or rank > best[0]:
                best = (rank, p)
    if best is None:
        raise FileNotFoundError("no stage5*/join folder under the run folder %s" % run_dir.name)
    return best[1]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def summarise_run(run_dir: Path, target: str | None = None, stage5: Path | None = None,
                  views: Iterable[str] = DEFAULT_VIEWS, progress=None) -> dict:
    """The whole summary of one chain run folder (<...>/<version>/<build>/<run id>)."""
    run_dir = Path(run_dir)
    stage5 = Path(stage5) if stage5 else find_stage5(run_dir)
    tags = stage5 / TAGS
    tags = tags if tags.is_file() else None
    out = {
        "tool": "tier_complexity",
        "tool_version": VERSION,
        "target": target,
        "version": run_dir.parent.parent.name,
        "build": run_dir.parent.name,
        "run": run_dir.name,
        "stage5": stage5.name,
        "metrics": list(METRICS),
        "quantile_method": "linear interpolation between order statistics (pandas/numpy default)",
        "dropped_rule": "rows with bb_count null (no Ghidra function) are counted, never added to a distribution",
        "inputs": {},
        "views": {},
    }
    if tags is not None:
        out["inputs"][TAGS] = sha256_file(tags)
    for view in views:
        joined = stage5 / "join" / view / JOINED
        if not joined.is_file():
            out["views"][view] = {"missing": True}
            continue
        if progress:
            progress("%s: %s" % (stage5.name, view))
        out["inputs"]["join/%s/%s" % (view, JOINED)] = sha256_file(joined)
        out["views"][view] = summarise_view(joined, view, tags)
        if out["target"] is None:
            out["target"] = _target_of(joined)
    return out


def _target_of(joined: Path) -> str | None:
    for row in iter_jsonl_gz(joined):
        return row.get("test_case")
    return None
