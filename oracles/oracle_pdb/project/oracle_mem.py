"""
oracle_mem.py - memory management for the oracle stage (no change in what is extracted; outputs byte-identical).

Why (2026-12-01 18:20): the oracle stage's peak was 10.3 GB on the 4.7.2 template; the editor binary has ~1.7x its
functions, so the editor and P_editor oracles would pass the 12 GB stage cap.  A tracemalloc profile of the
same code on OpenTTD 15.3 P (scratch copy) showed:
  * about half of what stays resident after parsing is the decoded raw line rows of the function records
    (json decoder objects); they are read only by build_functions and the origin loop, then never again;
  * the peak comes during the writes: json.dumps builds the whole document as one str, write_text encodes it
    to a second copy, on top of everything still resident (oracle_functions.json alone is 1.08 GB for the template).

M1  after the origin loop, drop the raw line rows (raw["functions"][i]["lines"]).
M2  write the large documents element by element: a top-level dict's list values and a top-level list are
    written one element at a time, each element with json.dumps (the C encoder; json.dump would fall back to
    the pure-Python encoder).  Separators and key order are json.dumps' defaults, so the bytes are identical.
Both are memory management, not a new oracle version (coordinator's distinction).
"""
from __future__ import annotations

import json

_dumps = json.dumps


def _key(k):
    # json.dumps' conversion of dict keys (str as is; int, float, bool, None to their JSON spelling)
    if isinstance(k, str):
        return _dumps(k)
    if k is True:
        return '"true"'
    if k is False:
        return '"false"'
    if k is None:
        return '"null"'
    if isinstance(k, (int, float)):
        return _dumps(_dumps(k))
    raise TypeError("keys must be str, int, float, bool or None, not %s" % type(k).__name__)


def _write_list(f, xs):
    f.write("[")
    first = True
    for x in xs:
        if not first:
            f.write(", ")
        f.write(_dumps(x))
        first = False
    f.write("]")


def stream_json(path, obj, encoding="utf-8"):
    """Same bytes as path.write_text(json.dumps(obj), encoding=encoding), without the whole document in memory."""
    with open(path, "w", encoding=encoding) as f:
        if isinstance(obj, dict):
            f.write("{")
            first = True
            for k, v in obj.items():
                if not first:
                    f.write(", ")
                f.write(_key(k) + ": ")
                if isinstance(v, list):
                    _write_list(f, v)
                else:
                    f.write(_dumps(v))
                first = False
            f.write("}")
        elif isinstance(obj, list):
            _write_list(f, obj)
        else:
            f.write(_dumps(obj))


M1 = ("    del rec_by_id\n",
      "    del rec_by_id\n"
      "    for _r in raw[\"functions\"]:   # oracle_mem M1: line rows are not read after the origin loop\n"
      "        _r.pop(\"lines\", None)\n", 1)
M2 = [
    ('(out / "oracle_functions.json").write_text(json.dumps(', '_stream_json(out / "oracle_functions.json", (', 1),
    ('(out / "oracle_vtables.json").write_text(json.dumps(', '_stream_json(out / "oracle_vtables.json", (', 1),
    ('(out / "oracle_classes.json").write_text(json.dumps(', '_stream_json(out / "oracle_classes.json", (', 1),
    ('(out / "oracle_publics.json").write_text(json.dumps(', '_stream_json(out / "oracle_publics.json", (', 1),
    ('(out / "pdb_tables.json").write_text(json.dumps(', '_stream_json(out / "pdb_tables.json", (', 1),
]
M2_GODOT = [('(out / VT_PUBLICS_FILE).write_text(json.dumps(', '_stream_json(out / VT_PUBLICS_FILE, (', 1)]
GLOBALS = {"_stream_json": stream_json}
VERSION = "oracle-mem.1"
