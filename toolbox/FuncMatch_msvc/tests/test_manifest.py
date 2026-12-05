"""The tool's files are the ones its manifest lists (the check that freeze_check.py made for tool_loop-v2).

`python tests/test_manifest.py --write` rewrites MANIFEST.json from the files as they are; do that only when a
new version is cut.  Hashes are taken over the text with LF line endings, so a checkout on any system agrees.
"""
import hashlib
import json
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
MANIFEST = TOOL / "MANIFEST.json"
TOOL_FILES = ["funcmatch_msvc/extract.py", "funcmatch_msvc/match.py", "funcmatch_msvc/ident.py",
              "funcmatch_msvc/msvc_demangle.py", "funcmatch_msvc/run_loop.py", "funcmatch_msvc/front/baseline.py",
              "funcmatch_msvc/front/pe_image.py", "funcmatch_msvc/front/pe_funcs.py"]
RUST_FILES = ["rs/Cargo.toml", "rs/Cargo.lock", "rs/src/main.rs", "rs/src/matcher.rs", "rs/src/pkl.rs", "rs/src/pyset.rs",
              "rs/src/side.rs"]


def sha(rel):
    return hashlib.sha256((TOOL / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def current():
    sys.path.insert(0, str(TOOL))
    import funcmatch_msvc
    from funcmatch_msvc import extract, ident, match
    from funcmatch_msvc.front import baseline
    return {
        "name": "FuncMatch_msvc",
        "version": funcmatch_msvc.__version__,
        "extract_version": extract.EXTRACT_VERSION,
        "output_identical_to": "tool_loop-v2 (2026-12-02), byte for byte at PYTHONHASHSEED=0",
        "tool_files": {f: sha(f) for f in TOOL_FILES},
        "rust_files": {f: sha(f) for f in RUST_FILES},
        "front_end_ported_from": baseline.PORTED_FROM,
        "packages": {"capstone": "5.0.7", "pefile": "2024.8.26", "numpy": "2.5.5"},
        "match_defaults": match.DEFAULTS,
        "ident_defaults": ident.DEFAULTS,
    }


def test_manifest_matches_the_files():
    try:
        cur = json.loads(json.dumps(current(), sort_keys=True))
    except ImportError as e:
        import pytest
        pytest.skip("matcher dependency not installed here: %s" % e.name)
    ref = json.loads(MANIFEST.read_text(encoding="utf-8"))
    bad = ["%s: manifest %r, now %r" % (k, ref.get(k), cur.get(k)) for k in sorted(set(ref) | set(cur)) if ref.get(k) != cur.get(k)]
    assert not bad, "\n".join(bad)


if __name__ == "__main__":
    if "--write" in sys.argv:
        MANIFEST.write_text(json.dumps(current(), indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print("wrote", MANIFEST)
    else:
        test_manifest_matches_the_files()
        print("MANIFEST OK")
