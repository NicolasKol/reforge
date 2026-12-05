"""
hand_check.py - part A, step 5: re-derive the dates of a sample of functions with different git tools than
the table used, and print both side by side for a person to read.

Who calls it: a person, after strata.py.
    .venv\\Scripts\\python.exe hand_check.py [--tag 15.3] [--cutoff all-evaluated] [--per-stratum 4] [--seed 7]
Reads:  <controls>/strata/<tag>/function_table.jsonl, the clone
Writes: <controls>/strata/<tag>/hand_check.json

Independent derivations (none of them is what the table used):
  body:  `git log -L<start>,<end>:<file> <tag>` - newest commit that touched the line range (no -w, no -C),
         so it may be NEWER than the table's blame date (whitespace), never older unless blame -C
         attributed moved lines to an older origin.
  name:  `git log --reverse -S<token> master -- src` - oldest commit that changed the number of occurrences
         of the string (substring, includes comments and strings), so it may be OLDER than the lexer's
         first-seen month, never newer unless the token only exists on a release branch.
  file:  `git log --follow --diff-filter=A <tag> -- <file>` - creation through renames, per file.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import subprocess
from pathlib import Path
from targets.lab import lab

CONTROLS = lab("controls", env="REFORGE_CONTROLS")
REPO = CONTROLS / "openttd-history"


def git(*a):
    return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat() if ts else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="15.3")
    ap.add_argument("--cutoff", default="all-evaluated")
    ap.add_argument("--per-stratum", type=int, default=4)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    rows = [json.loads(l) for l in open(CONTROLS / "strata" / a.tag / "function_table.jsonl", encoding="utf-8")]
    rnd = random.Random(a.seed)
    sample = []
    for key in ("structural", "naming"):
        for st in sorted({r["strata"][a.cutoff][key] for r in rows}):
            pool = [r for r in rows if r["strata"][a.cutoff][key] == st and r["name_token"]]
            sample += rnd.sample(pool, min(a.per_stratum, len(pool)))
    out = []
    for r in sample:
        k = r["key"]
        lg = git("log", "-L%d,%d:%s" % (k["start"], k["end"], k["file"]), "-s", "--format=%H|%at", a.tag).split("\n")
        newest = next((l.split("|") for l in lg if "|" in l), None)
        pick = git("log", "--reverse", "-S" + r["name_token"], "--format=%H|%at", "master", "--", "src").split("\n")
        oldest = next((l.split("|") for l in pick if "|" in l), None)
        fol = [l for l in git("log", "--follow", "--diff-filter=A", "--format=%at", a.tag, "--", k["file"]).split("\n") if l.strip()]
        rec = {"key": k, "strata": r["strata"][a.cutoff],
               "table_body_last": iso(r["body_last_author_time"]), "logL_newest": iso(int(newest[1])) if newest else None,
               "table_body_commit": r["body_last_commit"][:10] if r["body_last_commit"] else None, "logL_commit": newest[0][:10] if newest else None,
               "table_token_first_seen": r["name_token_first_seen"], "table_token_absent_at": r["name_token_absent_before"],
               "pickaxe_oldest": iso(int(oldest[1])) if oldest else None, "token": r["name_token"],
               "table_file_created": iso(r["file_created_author_time"]), "follow_created": iso(int(fol[-1])) if fol else None}
        out.append(rec)
        print("%-55s body %s | -L %s   token %-22s first-seen %s (absent %s) | -S %s   file %s | follow %s" % (
            (k["qual"] + " @" + k["file"])[:55], rec["table_body_last"], rec["logL_newest"], r["name_token"][:22],
            rec["table_token_first_seen"], rec["table_token_absent_at"], rec["pickaxe_oldest"], rec["table_file_created"], rec["follow_created"]))
    (CONTROLS / "strata" / a.tag / "hand_check.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
