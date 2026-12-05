"""
strata.py - part A, step 4: turn the recorded history evidence into per-task strata for any cutoff,
join the function table to the pilot's PDB oracle, and write the tables.

Who calls it: a person, or run_strata.py.
    .venv\\Scripts\\python.exe strata.py [--tags 15.2 15.3 16.0-RC1] [--margin-months 3]
Reads:  <controls>/strata/<tag>/{functions.jsonl, blame.json, file_created.json}
        <controls>/strata/names/{first_seen.json, snapshots.json}
        <controls>/cutoffs/cutoff_sources.json
        <lab>/truth/<tag>/P/truth/oracle_functions.json   (the pilot's PDB oracle, where it exists)
Writes: <controls>/strata/<tag>/function_table.jsonl  the joinable table (one row per function, all dates)
        <controls>/strata/<tag>/oracle_join.jsonl     one row per oracle project record -> function key
        <controls>/strata/strata_tables.json, strata_tables.md

Labels are computed only here, only from the recorded dates; nothing is judged.

  Effective cutoff E = stated cutoff + margin, rounded up to the next first-of-month 00:00 UTC.
  naming task      N_NEW_TOKEN   the function's name token did not exist anywhere in src/ of master before E,
                                 and the line that declares it was authored after E
                   N_NEW_DECL    the token existed, but the line that declares this function's name was
                                 written after E (renamed, re-signatured, or a new function reusing a name)
                   N_OLD         the name line was written before E
  structural task  S_NEW         every line of the function was written after E
                   S_CHANGED     some lines before, some after E
                   S_OLD         every line was written before E
  file flag        F_NEW         the file (followed through renames) was created after E
Operators and conversion functions have no name token; for naming they are classed by their name line only.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import statistics
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
LAB = lab("openttd")
TAGS = ("15.2", "15.3", "16.0-RC1")


def month_up(d: dt.datetime) -> dt.datetime:
    n = d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return n if n == d else (n.replace(day=28) + dt.timedelta(days=4)).replace(day=1)


def add_months(d: dt.date, m: int) -> dt.date:
    y, mo = divmod(d.month - 1 + m, 12)
    import calendar
    day = min(d.day, calendar.monthrange(d.year + y, mo + 1)[1])
    return dt.date(d.year + y, mo + 1, day)


def cutoff_set(margin):
    """The cutoffs the tables are computed for, from the vendor sources (see cutoff_sources.md)."""
    src = json.loads((CONTROLS / "cutoffs" / "cutoff_sources.json").read_text(encoding="utf-8"))
    rows = []
    for r in src:
        if r["group"] != "reforge":
            continue
        if r["cutoff_date_iso"] and ("training" in (r["cutoff_term"] or "") or "Sonnet" not in r["model"]):
            rows.append((r["model"], r["cutoff_term"], r["cutoff_date_iso"], r["firmness"], r["url"]))
        elif not r["cutoff_date_iso"]:
            rows.append((r["model"], "release date (no cutoff published)", r["release_date_iso"], r["firmness"], r["url"]))
    named = {}
    for model, term, d, firm, url in rows:
        named.setdefault(d, []).append(model)
    cutoffs = []
    for d, models in sorted(named.items()):
        base = dt.date.fromisoformat(d)
        stated_end = dt.datetime.combine(base + dt.timedelta(days=1), dt.time(), dt.timezone.utc)
        eff = month_up(dt.datetime.combine(add_months(base, margin) + dt.timedelta(days=1), dt.time(), dt.timezone.utc))
        cutoffs.append({"id": d, "models": models, "stated_end_utc": stated_end.isoformat(), "effective_utc": eff.isoformat()})
    # the union bound over every evaluated model, and the current frontier (June 2026 per vendor pages)
    latest = max(c["effective_utc"] for c in cutoffs)
    cutoffs.append({"id": "all-evaluated", "models": ["every REFORGE-evaluated model"], "stated_end_utc": None, "effective_utc": latest})
    base = dt.date(2026, 6, 30)
    cutoffs.append({"id": "2026-06-30", "models": ["current Anthropic/OpenAI frontier (Opus 5.5, Sonnet 5.5, GPT-6.2 Sol, ...)"],
                    "stated_end_utc": "2026-07-01T00:00:00+00:00",
                    "effective_utc": month_up(dt.datetime.combine(add_months(base, margin) + dt.timedelta(days=1), dt.time(), dt.timezone.utc)).isoformat()})
    return cutoffs


def load_names():
    snaps = json.loads((CONTROLS / "strata" / "names" / "snapshots.json").read_text(encoding="utf-8"))["snapshots"]
    first = json.loads((CONTROLS / "strata" / "names" / "first_seen.json").read_text(encoding="utf-8"))
    return snaps, first


def name_token(f):
    if f["kind"] in ("CONSTRUCTOR", "DESTRUCTOR"):
        return (f["class"] or f["qual"].rsplit("::", 1)[0]).split("::")[-1].split("<")[0].lstrip("~")
    if f["name"].startswith("operator") or f["kind"] == "CONVERSION_FUNCTION":
        return None
    return f["name"].split("<")[0]


def build_table(tag, snaps, first):
    sdir = CONTROLS / "strata" / tag
    funcs = [json.loads(l) for l in open(sdir / "functions.jsonl", encoding="utf-8")]
    bl = json.loads((sdir / "blame.json").read_text(encoding="utf-8"))["files"]
    fc = json.loads((sdir / "file_created.json").read_text(encoding="utf-8"))
    snap_ts = [dt.datetime.fromisoformat(s["boundary_utc"]).timestamp() for s in snaps]
    rows = []
    for f in funcs:
        b = bl.get(f["file"])
        if not b:
            continue
        commits = b["commits"]
        lt = [commits[b["lines"][i - 1]][1] for i in range(f["start"], f["end"] + 1) if 0 < i <= len(b["lines"])]
        lc = [commits[b["lines"][i - 1]][0] for i in range(f["start"], f["end"] + 1) if 0 < i <= len(b["lines"])]
        nl = f["name_line"]
        tok = name_token(f)
        fs = first.get(tok) if tok else None
        row = {
            "key": {"file": f["file"], "start": f["start"], "end": f["end"], "qual": f["qual"]},
            "usr": f["usr"], "kind": f["kind"], "display": f["display"], "class": f["class"],
            "is_template": f["is_template"], "virtual": f["virtual"], "in_header": f["in_header"],
            "macro_expanded": f["macro_expanded"], "lines": f["end"] - f["start"] + 1,
            "dir": "/".join(f["file"].split("/")[:2]) if f["file"].count("/") >= 2 else f["file"],
            "name_token": tok,
            "name_token_first_seen": snaps[fs]["label"] if fs is not None else None,
            "name_token_first_seen_ts": snap_ts[fs] if fs is not None else None,
            "name_token_absent_before": snaps[fs - 1]["label"] if fs else None,
            "name_line_author_time": commits[b["lines"][nl - 1]][1] if 0 < nl <= len(b["lines"]) else None,
            "name_line_commit": commits[b["lines"][nl - 1]][0] if 0 < nl <= len(b["lines"]) else None,
            "body_first_author_time": min(lt) if lt else None,
            "body_last_author_time": max(lt) if lt else None,
            "body_last_commit": lc[lt.index(max(lt))] if lt else None,
            "line_author_times": lt,
            "file_created_author_time": (fc.get(f["file"]) or {}).get("author_time"),
            "file_created_as": (fc.get(f["file"]) or {}).get("created_as"),
        }
        rows.append(row)
    return rows


def classify(r, E):
    late_line = r["name_line_author_time"] is not None and r["name_line_author_time"] >= E
    if r["name_token"] is not None and r["name_token_first_seen_ts"] is not None and r["name_token_first_seen_ts"] > E and late_line:
        # both: absent from every master snapshot before E, and the line naming it authored after E (a commit
        # can reach master months after its author date; the earlier of the two dates decides)
        n = "N_NEW_TOKEN"
    elif r["name_line_author_time"] is not None and r["name_line_author_time"] >= E:
        n = "N_NEW_DECL"
    else:
        n = "N_OLD"
    lt = r["line_author_times"]
    after = sum(1 for t in lt if t >= E)
    s = "S_NEW" if lt and after == len(lt) else ("S_CHANGED" if after else "S_OLD")
    fnew = r["file_created_author_time"] is not None and r["file_created_author_time"] >= E
    return n, s, fnew, after


def oracle_join(tag, rows):
    """Join the pilot's PDB oracle to the function table: same file, the record's line rows inside the
    function's extent (innermost extent wins), then compare names."""
    of = LAB / "truth" / tag / "P" / "truth" / "oracle_functions.json"
    if not of.is_file():
        return None, None
    o = json.loads(of.read_text(encoding="utf-8"))
    src_root = str(LAB / "src" / ("openttd-" + tag)).lower() + os.sep
    by_file = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_file[r["key"]["file"]].append(i)
    out, stats = [], collections.Counter()
    for f in o["functions"]:
        df = (f.get("dominant_file") or "")
        if not df.lower().startswith(src_root):
            stats["record not dominated by an OpenTTD source file"] += 1
            continue
        rel = os.path.relpath(df, src_root).replace("\\", "/")
        if rel.startswith("src/3rdparty/"):
            stats["record in src/3rdparty"] += 1
            continue
        stats["project records"] += 1
        lo, hi = f.get("line_min"), f.get("line_max")
        cands = [i for i in by_file.get(rel, []) if lo is not None and rows[i]["key"]["start"] <= lo and hi <= rows[i]["key"]["end"]]
        size = sum(int(r["high"], 16) - int(r["low"], 16) for r in f["ranges"])
        if not cands:
            stats["  no function extent contains the record's lines"] += 1
            out.append({"function_id": f["function_id"], "name": f["name"], "file": rel, "line_min": lo, "line_max": hi, "bytes": size, "key": None, "match": "NO_EXTENT"})
            continue
        best = min(cands, key=lambda i: rows[i]["lines"])
        q = rows[best]["key"]["qual"]
        pn = f["name"]
        strip = lambda s: "".join(ch for ch in _strip_targs(s))
        if pn == q:
            m = "NAME_EXACT"
        elif strip(pn) == strip(q):
            m = "NAME_EXACT_MODULO_TEMPLATE_ARGS"
        elif "<lambda" in pn or "`" in pn:
            m = "LAMBDA_OR_LOCAL_IN_FUNCTION"
        else:
            m = "NAME_DIFFERS"
        out.append({"function_id": f["function_id"], "name": pn, "file": rel, "line_min": lo, "line_max": hi, "bytes": size,
                    "key": rows[best]["key"], "match": m, "rva": int(f["ranges"][0]["low"], 16)})
    # identical-code folding: a record whose name differs but that starts at the address of a record whose name
    # matched carries the line rows of the function it was folded into
    good = {j["rva"] for j in out if j.get("match", "").startswith("NAME_EXACT")}
    for j in out:
        if j["match"] == "NAME_DIFFERS" and j.get("rva") in good:
            j["match"] = "FOLDED_INTO_A_MATCHED_RECORD"
            j["key"] = None
    for j in out:
        if j["key"] is not None or j["match"] == "FOLDED_INTO_A_MATCHED_RECORD":
            stats["  joined: " + j["match"]] += 1
    return out, dict(stats)


def _strip_targs(s):
    depth = 0
    for ch in s:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif depth == 0:
            yield ch


def describe(rows, idxs):
    if not idxs:
        return {"n": 0}
    sel = [rows[i] for i in idxs]
    kinds = collections.Counter(r["kind"] for r in sel)
    dirs = collections.Counter(r["dir"] for r in sel)
    return {"n": len(sel), "lines": sum(r["lines"] for r in sel),
            "median_lines": statistics.median(r["lines"] for r in sel),
            "share_methods": round(sum(1 for r in sel if r["kind"] in ("CXX_METHOD", "CONSTRUCTOR", "DESTRUCTOR", "CONVERSION_FUNCTION")) / len(sel), 3),
            "share_templates": round(sum(1 for r in sel if r["is_template"]) / len(sel), 3),
            "share_virtual": round(sum(1 for r in sel if r["virtual"]) / len(sel), 3),
            "share_in_header": round(sum(1 for r in sel if r["in_header"]) / len(sel), 3),
            "share_script_api": round(sum(1 for r in sel if r["key"]["file"].startswith("src/script/")) / len(sel), 3),
            "kinds": dict(kinds.most_common()),
            "top_dirs": dict(dirs.most_common(8))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tags", nargs="*", default=list(TAGS))
    ap.add_argument("--margin-months", type=int, default=3)
    a = ap.parse_args(argv)
    snaps, first = load_names()
    cutoffs = cutoff_set(a.margin_months)
    tables = {"margin_months": a.margin_months, "cutoffs": cutoffs, "tags": {}}
    for tag in a.tags:
        rows = build_table(tag, snaps, first)
        sdir = CONTROLS / "strata" / tag
        join, jstats = oracle_join(tag, rows)
        bytes_by_key = collections.defaultdict(int)
        if join:
            for j in join:
                if j["key"]:
                    bytes_by_key[json.dumps(j["key"], sort_keys=True)] += j["bytes"]
            with open(sdir / "oracle_join.jsonl", "w", encoding="utf-8") as fh:
                for j in join:
                    fh.write(json.dumps(j) + "\n")
        per_tag = {"functions": len(rows), "lines": sum(r["lines"] for r in rows), "oracle_join": jstats, "by_cutoff": {}}
        for c in cutoffs:
            E = dt.datetime.fromisoformat(c["effective_utc"]).timestamp()
            groups = collections.defaultdict(list)
            for i, r in enumerate(rows):
                n, s, fnew, after = classify(r, E)
                r.setdefault("strata", {})[c["id"]] = {"naming": n, "structural": s, "file_new": fnew, "lines_after": after}
                groups["naming:" + n].append(i)
                groups["structural:" + s].append(i)
                if fnew:
                    groups["file:F_NEW"].append(i)
            tot_lines = per_tag["lines"]
            tot_bytes = sum(bytes_by_key.values())
            cell = {"effective_utc": c["effective_utc"], "lines_written_after": sum(r["strata"][c["id"]]["lines_after"] for r in rows)}
            for g, idxs in sorted(groups.items()):
                lines = sum(rows[i]["lines"] for i in idxs)
                by = sum(bytes_by_key.get(json.dumps(rows[i]["key"], sort_keys=True), 0) for i in idxs)
                cell[g] = {"functions": len(idxs), "share_functions": round(len(idxs) / len(rows), 4),
                           "lines": lines, "share_lines": round(lines / tot_lines, 4),
                           "binary_bytes": by if bytes_by_key else None,
                           "share_binary_bytes": round(by / tot_bytes, 4) if tot_bytes else None}
            cell["describe"] = {g: describe(rows, groups[g]) for g in ("naming:N_NEW_TOKEN", "naming:N_NEW_DECL", "naming:N_OLD", "structural:S_NEW", "structural:S_CHANGED", "structural:S_OLD")}
            per_tag["by_cutoff"][c["id"]] = cell
        with open(sdir / "function_table.jsonl", "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        tables["tags"][tag] = per_tag
        print("%s: %d functions; oracle join %s" % (tag, len(rows), jstats))
    (CONTROLS / "strata" / "strata_tables.json").write_text(json.dumps(tables, indent=1), encoding="utf-8")
    write_md(tables)


def write_md(t):
    L = ["# Strata tables (generated by strata.py)", "", "Margin: %d months; effective cutoff rounded up to the next month start." % t["margin_months"], ""]
    L += ["| cutoff id | models | effective (UTC) |", "|---|---|---|"]
    for c in t["cutoffs"]:
        L.append("| %s | %s | %s |" % (c["id"], "; ".join(c["models"]), c["effective_utc"][:10]))
    for tag, v in t["tags"].items():
        L += ["", "## %s — %d functions, %d lines" % (tag, v["functions"], v["lines"]), ""]
        L += ["| cutoff | N_NEW_TOKEN fn (lines) | N_NEW_DECL fn (lines) | N_OLD fn | S_NEW fn (lines) | S_CHANGED fn (lines) | S_OLD fn | F_NEW fn | lines written after |",
              "|---|---|---|---|---|---|---|---|---|"]
        for cid, cell in v["by_cutoff"].items():
            g = lambda k: cell.get(k, {"functions": 0, "share_functions": 0, "lines": 0, "share_lines": 0})
            f = lambda k: "%d (%.1f %%; %.1f %% of lines)" % (g(k)["functions"], 100 * g(k)["share_functions"], 100 * g(k)["share_lines"])
            L.append("| %s | %s | %s | %d | %s | %s | %d | %d | %d (%.1f %%) |" % (
                cid, f("naming:N_NEW_TOKEN"), f("naming:N_NEW_DECL"), g("naming:N_OLD")["functions"], f("structural:S_NEW"),
                f("structural:S_CHANGED"), g("structural:S_OLD")["functions"], g("file:F_NEW")["functions"],
                cell["lines_written_after"], 100 * cell["lines_written_after"] / v["lines"]))
    (CONTROLS / "strata" / "strata_tables.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
