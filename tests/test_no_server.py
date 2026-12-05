"""Nothing in the tree assumes a server: results are files, the pipeline is a command line.

Scans the code, the build files and the compose files for web-server packages, listening ports and database or
queue clients.  The thesis notebooks under bench/reports are records with stored outputs and are not scanned.
"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKIP_PARTS = {".git", ".venv", "venv-ts", "node_modules", "target", "__pycache__", "dist"}
SKIP_FILES = {"package-lock.json", "test_no_server.py"}
SUFFIXES = {".py", ".toml", ".yml", ".yaml", ".txt", ".ps1", ".sh", ".json", ".ts", ".tsx"}
PATTERNS = [
    (re.compile(r"^\s*(from|import)\s+(fastapi|uvicorn|starlette|flask|django|aiohttp\.web|redis|psycopg2|pika)\b", re.M), "imports a server, database or queue package"),
    (re.compile(r"^\s*(fastapi|uvicorn|starlette|flask|redis|psycopg2(-binary)?|pika|pydantic-settings)\s*([<>=\[]|$)", re.M | re.I), "requires a server, database or queue package"),
    (re.compile(r"https?://(localhost|127\.0\.0\.1):\d+"), "names a local server address"),
    (re.compile(r"^\s*EXPOSE\s+\d+", re.M), "exposes a port"),
    (re.compile(r"image:\s*(postgres|redis|docker\.n8n\.io)", re.I), "starts a database, queue or workflow service"),
]


def scanned():
    for p in sorted(REPO.rglob("*")):
        rel = p.relative_to(REPO)
        if not p.is_file() or set(rel.parts) & SKIP_PARTS or p.name in SKIP_FILES:
            continue
        if rel.parts[:2] == ("bench", "reports") or rel.parts[:3] == ("ui", "public", "data"):
            continue
        if p.suffix in SUFFIXES or p.name.endswith("Dockerfile"):
            yield p


def test_no_file_assumes_a_server():
    hits = []
    for p in scanned():
        text = p.read_text(encoding="utf-8", errors="replace")
        for pat, what in PATTERNS:
            for m in pat.finditer(text):
                # the lab UI's own dev server (vite) and its tests are a build-time tool, not a backend
                if p.relative_to(REPO).parts[0] == "ui" and "localhost" in m.group(0):
                    continue
                hits.append("%s:%d %s: %s" % (p.relative_to(REPO).as_posix(), text.count("\n", 0, m.start()) + 1, what, m.group(0).strip()[:60]))
    assert not hits, "\n".join(hits)
