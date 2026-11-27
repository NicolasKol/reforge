"""Convert a fix-branch replay pickle into a JSON overlay the exporter can read.

The pickle is the output of journal_work/review/scripts/fixbranch/replay.py:
a dict with the keys meta, oracle, oracle_report, align, align_report, joined,
violations, join_report, where `joined` is the list of stage-5 rows
(JoinedFunctionRow.model_dump() plus test_case/opt) and `align` maps
(test_case, opt) to an alignment_pairs document.

Only `joined`, `align` and the joiner identity are carried over; the overlay
replaces joined_functions.jsonl and alignment_pairs.json of an artifact tree
when a bundle is exported. Nothing is approximated: if the pickle does not
have the expected shape this script stops.

Unpickling executes code. Only convert pickles you produced yourself.

usage: python pickle_to_replay.py --pickle <replay.pkl> --out <overlay.json>
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pickle
import sys
from pathlib import Path

OVERLAY_FORMAT = "reforge-lab-replay-overlay"
OVERLAY_VERSION = 1
REQUIRED_KEYS = ("meta", "align", "joined", "join_report", "violations")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--pickle", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    raw = args.pickle.read_bytes()
    data = pickle.loads(raw)

    if not isinstance(data, dict):
        raise SystemExit(f"expected a dict at the top level, got {type(data).__name__}")
    missing = [k for k in REQUIRED_KEYS if k not in data]
    if missing:
        raise SystemExit(f"pickle lacks keys {missing}; found {sorted(data)}")

    joined = data["joined"]
    if not isinstance(joined, list) or not joined or not all(isinstance(r, dict) for r in joined):
        raise SystemExit("`joined` is not a non-empty list of dict rows")

    binaries_with_violations = sorted(
        f"{tc}|{opt}" for (tc, opt), v in data["violations"].items() if v
    )

    overlay = {
        "format": OVERLAY_FORMAT,
        "version": OVERLAY_VERSION,
        "converted_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": {
            # File name only: the overlay is shared, and the hash below identifies the pickle.
            "pickle_path": args.pickle.name,
            "pickle_sha256": hashlib.sha256(raw).hexdigest(),
            "pickle_bytes": len(raw),
            "pickle_mtime": dt.datetime.fromtimestamp(
                args.pickle.stat().st_mtime, dt.timezone.utc
            ).isoformat(timespec="seconds"),
        },
        "replay_meta": data["meta"],
        "joined": joined,
        "alignment": {f"{tc}|{opt}": doc for (tc, opt), doc in data["align"].items()},
        "join_reports": {
            f"{tc}|{opt}": {
                "joiner_version": rep.get("joiner_version"),
                "profile_id": rep.get("profile_id"),
                "schema_version": rep.get("schema_version"),
            }
            for (tc, opt), rep in data["join_report"].items()
        },
        "oracle_versions": sorted(
            {
                str(doc["oracle_version"])
                for doc in data.get("oracle", {}).values()
                if doc.get("oracle_version") is not None
            }
        ),
        "binaries_with_invariant_violations": binaries_with_violations,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    # allow_nan=False: a NaN anywhere means a value was lost on the way into
    # the pickle, and the bundle must not paper over that. Serialise first, so
    # a failure leaves no half-written overlay behind.
    text = json.dumps(overlay, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    tmp = args.out.with_name(args.out.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(args.out)

    tiers: dict[str, int] = {}
    for r in joined:
        t = r.get("confidence_tier") or "<none>"
        tiers[t] = tiers.get(t, 0) + 1
    print(f"wrote {args.out} ({args.out.stat().st_size} bytes)")
    print(f"rows: {len(joined)}  binaries: {len(overlay['alignment'])}  tiers: {dict(sorted(tiers.items()))}")
    print(f"binaries with invariant violations: {len(binaries_with_violations)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
