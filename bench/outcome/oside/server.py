"""Start and stop one dedicated OpenTTD server in its own run folder, local only."""
from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path

from .admin import AdminClient
from targets.lab import lab_root

GS_SRC = Path(__file__).resolve().parent / "gs" / "OutcomePlayer"
LEDGER = lab_root() / "outcome" / "server_ledger.jsonl"

CFG_TEMPLATE = """[misc]
savegame_format = {savefmt}
[gui]
autosave_interval = 0
autosave_on_exit = false
threaded_saves = false
keep_all_autosave = false
[network]
server_port = {port}
server_admin_port = {admin_port}
allow_insecure_admin_login = true
server_admin_chat = false
server_game_type = local
server_name = outcome-lab
pause_on_join = true
min_active_clients = 0
reload_cfg = false
[server_bind_addresses]
127.0.0.1 =
[construction]
command_pause_level = 3
[difficulty]
max_no_competitors = 0
[game_creation]
map_x = {map_x}
map_y = {map_y}
starting_year = 1950
landscape = temperate
town_name = english
[game_scripts]
OutcomePlayer =
{extra}
[version]
version_string = 15.3
ini_version = 7
"""


def visible_windows(pid: int, title_part: str = "OpenTTD"):
    """Visible top-level windows owned by pid, or titled like OpenTTD (console hosts own
    console windows, so the title is checked across all processes too)."""
    import ctypes
    from ctypes import wintypes as W
    u = ctypes.WinDLL("user32")
    found = []

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def cb(h, _):
        if u.IsWindowVisible(h):
            p = W.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, buf, 256)
            if p.value == pid or title_part in buf.value:
                found.append((p.value, buf.value))
        return True
    u.EnumWindows(cb, 0)
    return found


def lower_own_priority():
    import ctypes
    k = ctypes.WinDLL("kernel32")
    k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)   # BELOW_NORMAL_PRIORITY_CLASS


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_run_folder(template: Path, run_dir: Path) -> Path:
    """Hard-link the template's files into run_dir/game (same volume), copy nothing big."""
    game = run_dir / "game"
    for root, dirs, files in os.walk(template):
        rel = Path(root).relative_to(template)
        (game / rel).mkdir(parents=True, exist_ok=True)
        if "OutcomePlayer" in rel.parts:
            continue
        for f in files:
            src, dst = Path(root) / f, game / rel / f
            if not dst.exists():
                try:
                    os.link(src, dst)
                except OSError:
                    shutil.copy2(src, dst)
    (game / "save").mkdir(exist_ok=True)
    gs = game / "game" / "OutcomePlayer"          # the scripted player: always the current source copy
    shutil.rmtree(gs, ignore_errors=True)
    shutil.copytree(GS_SRC, gs)
    return game


class Server:
    def __init__(self, run_dir: Path, template: Path, seed: int, map_x: int = 8, map_y: int = 8,
                 savefmt: str = "none", extra_cfg: str = ""):
        self.run_dir = Path(run_dir)
        self.game = make_run_folder(Path(template), self.run_dir)
        self.port, self.admin_port = free_port(), free_port()
        self.password = secrets.token_hex(12)
        self.seed = seed
        cfg = self.game / "openttd.cfg"
        cfg.write_text(CFG_TEMPLATE.format(savefmt=savefmt, port=self.port, admin_port=self.admin_port,
                                           map_x=map_x, map_y=map_y, extra=extra_cfg))
        (self.game / "secrets.cfg").write_text(f"[network]\nadmin_password = {self.password}\n")
        self.cfg = cfg
        self.proc = None
        self.admin = None
        self.t_start_ns = None

    def start(self, timeout: float = 60.0) -> AdminClient:
        exe = self.game / "target.exe"
        args = [str(exe), "-D", f"127.0.0.1:{self.port}", "-c", str(self.cfg), "-X", "-x",
                "-G", str(self.seed)]
        self.log = open(self.run_dir / "server_stdout.txt", "wb")
        self.t_start_ns = time.perf_counter_ns()
        # Invisible to the person at the machine: the dedicated server allocates its own console
        # if it has none, so it is given a new console whose window is created hidden; it runs at
        # below-normal priority. visible_windows() checks this after start.
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        self.proc = subprocess.Popen(args, cwd=self.game, stdin=subprocess.DEVNULL,
                                     stdout=self.log, stderr=subprocess.STDOUT, startupinfo=si,
                                     creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        end = time.monotonic() + timeout
        last = None
        self.windows_seen = []
        while time.monotonic() < end:
            w = visible_windows(self.proc.pid)       # also during start-up, not only afterwards
            if w:
                self.proc.kill()
                raise RuntimeError(f"server shows a visible window: {w}")
            if self.proc.poll() is not None:
                raise RuntimeError(f"server exited with {self.proc.returncode} before the admin port opened")
            try:
                self.admin = AdminClient(self.admin_port, self.password)
                self.windows_seen = visible_windows(self.proc.pid)
                if self.windows_seen:
                    self.proc.kill()
                    raise RuntimeError(f"server shows a visible window: {self.windows_seen}")
                return self.admin
            except OSError as e:
                last = e
                time.sleep(0.05)
        raise TimeoutError(f"admin port {self.admin_port} did not open: {last}")

    def stop(self, timeout: float = 20.0):
        if self.admin and not self.admin.closed:
            try:
                self.admin.rcon("quit")
            except OSError:
                pass
        if self.proc:
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        if self.admin:
            self.admin.close()
        if getattr(self, "log", None):
            self.log.close()
        import json   # ledger of every server start: how many runs, how long, any window seen
        with open(LEDGER, "a") as f:
            f.write(json.dumps({"t_wall": time.strftime("%Y-%m-%dT%H:%M:%S"), "run_dir": str(self.run_dir),
                                "pid": self.proc.pid if self.proc else None,
                                "seconds": round((time.perf_counter_ns() - self.t_start_ns) / 1e9, 2) if self.t_start_ns else None,
                                "exit": self.proc.returncode if self.proc else None,
                                "visible_windows": getattr(self, "windows_seen", None)}) + "\n")
        return self.proc.returncode if self.proc else None
