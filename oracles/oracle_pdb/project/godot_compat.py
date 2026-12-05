"""
godot_compat.py - lets the OpenTTD pilot's truth-side code run on the Godot corpus without editing it.

Import this module FIRST in any Godot process: it points the pilot modules at the Godot lab (they read
REFORGE_LAB_OPENTTD at import time) and provides `derive()`, which builds a Godot variant of one pilot
function from its source text with an explicit, counted list of substitutions.

Why derive instead of copy: the pilot's driver functions (oracle_pilot.process, crosscheck_pilot.check,
control_totals.main, pairs_pilot.run) hard-code three OpenTTD facts - the artifact file names
(openttd.exe/.pdb/.map), the source checkout (src/openttd-<release>/src/) and its 3rdparty folder.  Every
other line is reused verbatim.  Each substitution must occur exactly the stated number of times in the
current upstream source, otherwise derive() raises - so a change upstream cannot silently bypass this.
The derived source text and the upstream file's sha256 are written next to the outputs (provenance).

The change that would make this module unnecessary (proposed to the pilot's owner, not made here):
take the artifact base name and the project source roots from the build receipt.
"""
from __future__ import annotations

import hashlib
import inspect
import os
import sys
import textwrap
from pathlib import Path
from targets.lab import lab

LAB = lab("godot")
ANALYST = LAB.parent / "godot_analyst"
os.environ["REFORGE_LAB_OPENTTD"] = str(LAB)          # read by oracle_pilot, grade_pilot, pairs_pilot, build_openttd

HERE = Path(__file__).resolve().parent
DERIVED_LOG = []


def derive(func, subs, extra_globals=None):
    """func's source with each (old, new, expected_count) substitution applied; compiled in a copy of
    func's module globals (updated by extra_globals).  Returns the new function."""
    src = textwrap.dedent(inspect.getsource(func))
    for old, new, count in subs:
        n = src.count(old)
        if n != count:
            raise RuntimeError("derive(%s.%s): %r occurs %d times, expected %d - upstream changed, review godot_compat"
                               % (func.__module__, func.__name__, old, n, count))
        src = src.replace(old, new)
    g = dict(func.__globals__)
    g.update(extra_globals or {})
    name = "<%s.%s derived for Godot>" % (func.__module__, func.__name__)
    exec(compile(src, name, "exec"), g)
    up = Path(inspect.getsourcefile(func))
    DERIVED_LOG.append({"function": "%s.%s" % (func.__module__, func.__name__), "upstream_file": str(up),
                        "upstream_sha256": hashlib.sha256(up.read_bytes()).hexdigest(),
                        "substitutions": [{"old": o, "new": n_, "count": c} for o, n_, c in subs], "derived_source": src})
    return g[func.__name__]
