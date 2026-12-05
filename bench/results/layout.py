"""The one layout of result files.

Two roots, both outside the repository and both taken from the environment:
    REFORGE_RESULTS   everything a reader of results may see: claims, grades, tables, records
    REFORGE_TRUTH     oracle output, PDBs, map files; tools, adapters and the UI never read it

Folder names are key=value pairs, so a reader (DuckDB with hive partitioning) gets the keys as columns:

    <REFORGE_RESULTS>/
      claims/tool=<name>/tool_version=<v>/binary_type=<type>/target=<project>/subject=<build or a__b>/run=<id>/
          claims.jsonl      one claim per line: binary_sha256, kind, address, value, route, attrs
          run.json          parameters, input hashes, seconds, peak memory, host
      grades/judge=<name>/judge_version=<v>/binary_type=<type>/target=<project>/subject=<...>/run=<id>/
          grade.json        aggregate counts only, as the judge gives them
      grades/consultations.jsonl    one line per judge call: who, claims sha256, time
      tables/<table_id>.parquet     derived tables
      tables/<table_id>/            a derived summary kept as JSON (one file per target) with its RESULT.md
      records/numbers.json          the frozen numbered records (id, value, source, status)

The published data release keeps its own layout (layout_v1.py) and is never rewritten.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def results_root() -> Path:
    return Path(os.environ.get("REFORGE_RESULTS") or "results")


def truth_root() -> Path:
    return Path(os.environ.get("REFORGE_TRUTH") or "truth")


def _part(key: str, value: str) -> str:
    value = str(value)
    if not _SAFE.match(value):
        raise ValueError("%s=%r cannot be a folder name (letters, digits, . _ + - only)" % (key, value))
    return "%s=%s" % (key, value)


def subject(build: str, other: str | None = None) -> str:
    """One build, or a pair of builds as <old>__<new>."""
    return build if other is None else "%s__%s" % (build, other)


def claims_dir(tool: str, tool_version: str, binary_type: str, target: str, subject: str, run: str) -> Path:
    return results_root().joinpath("claims", _part("tool", tool), _part("tool_version", tool_version),
                                   _part("binary_type", binary_type), _part("target", target),
                                   _part("subject", subject), _part("run", run))


def grades_dir(judge: str, judge_version: str, binary_type: str, target: str, subject: str, run: str) -> Path:
    return results_root().joinpath("grades", _part("judge", judge), _part("judge_version", judge_version),
                                   _part("binary_type", binary_type), _part("target", target),
                                   _part("subject", subject), _part("run", run))


def consultations_log() -> Path:
    return results_root() / "grades" / "consultations.jsonl"


def table(table_id: str) -> Path:
    return results_root() / "tables" / (_part("table", table_id).split("=", 1)[1] + ".parquet")


def table_dir(table_id: str) -> Path:
    """Folder of a derived summary written as JSON files plus a RESULT.md."""
    return results_root() / "tables" / _part("table", table_id).split("=", 1)[1]


def records_file() -> Path:
    return results_root() / "records" / "numbers.json"


def keys_of(path: Path) -> dict:
    """The key=value parts of a path inside the layout."""
    return dict(p.split("=", 1) for p in Path(path).parts if "=" in p)
