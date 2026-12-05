"""TRUTH SIDE, intrusive, separate runs only: which functions run during an action.

Method: one-shot software breakpoints (0xCC) at every PDB function start, armed while the game
is paused. A hit restores the byte, rewinds RIP and records the function; each function is seen
once per arming. Protocol per action: arm -> wait `settle` s (functions that run anyway while
paused fire and are removed) -> act -> wait -> collect the hits -> restore every remaining byte.
The debugger never detaches; kill-on-exit is set, so a failure ends the process silently instead
of leaving 0xCC bytes behind.

Validation (see report): the command handler the action must reach is hit, placebo actions hit no
command handler, and the two repetitions of each action agree.
"""
from __future__ import annotations

import ctypes
import json
import queue
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.restype = W.HANDLE
k32.OpenThread.restype = W.HANDLE
k32.WriteProcessMemory.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.FlushInstructionCache.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.c_size_t]
k32.VirtualProtectEx.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.c_size_t, W.DWORD, ctypes.POINTER(W.DWORD)]

EXCEPTION_DEBUG_EVENT, CREATE_THREAD, CREATE_PROCESS, EXIT_THREAD, EXIT_PROCESS, LOAD_DLL = 1, 2, 3, 4, 5, 6
DBG_CONTINUE, DBG_EXCEPTION_NOT_HANDLED = 0x00010002, 0x80010001
BP = 0x80000003


class DEBUG_EVENT(ctypes.Structure):
    _fields_ = [("code", W.DWORD), ("pid", W.DWORD), ("tid", W.DWORD), ("_pad", W.DWORD), ("u", ctypes.c_ubyte * 160)]


class FuncCov:
    def __init__(self, pid: int, image_base: int, text_range: tuple[int, int]):
        self.pid, self.base, self.text = pid, image_base, text_range
        self.cmd: "queue.Queue" = queue.Queue()
        self.res: "queue.Queue" = queue.Queue()
        self.armed: dict[int, int] = {}       # addr -> original byte
        self.ever_armed: set[int] = set()     # a hit can arrive after its byte was restored
        self.hits: list[tuple[int, int]] = []  # (t_ns, rva)
        self.other_exceptions = 0
        self.alive = True
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()
        ok = self.res.get(timeout=20)
        if ok is not True:
            raise RuntimeError(f"attach failed: {ok}")

    # ---- called from other threads
    def arm(self, rvas):
        self.cmd.put(("arm", list(rvas)))
        return self.res.get(timeout=60)

    def collect_and_disarm(self):
        self.cmd.put(("disarm", None))
        return self.res.get(timeout=60)

    def take_hits(self):
        self.cmd.put(("take", None))
        return self.res.get(timeout=60)

    # ---- debugger thread
    def _write(self, addr, b: bytes):
        n = ctypes.c_size_t()
        return k32.WriteProcessMemory(self.h, addr, b, len(b), ctypes.byref(n))

    def _read1(self, addr):
        buf = ctypes.create_string_buffer(1)
        n = ctypes.c_size_t()
        k32.ReadProcessMemory(self.h, addr, buf, 1, ctypes.byref(n))
        return buf.raw[0]

    def _protect(self, writable: bool):
        old = W.DWORD()
        a, b = self.text
        k32.VirtualProtectEx(self.h, self.base + a, b - a, 0x40 if writable else 0x20, ctypes.byref(old))

    def _do_arm(self, rvas):
        self._protect(True)
        for r in rvas:
            a = self.base + r
            if a in self.armed:
                continue
            self.armed[a] = self._read1(a)
            self._write(a, b"\xcc")
        self._protect(False)
        k32.FlushInstructionCache(self.h, self.base + self.text[0], self.text[1] - self.text[0])
        return len(self.armed)

    def _do_disarm(self):
        self._protect(True)
        for a, b in self.armed.items():
            self._write(a, bytes([b]))
        n = len(self.armed)
        self.armed.clear()
        self._protect(False)
        k32.FlushInstructionCache(self.h, self.base + self.text[0], self.text[1] - self.text[0])
        return n

    def _rewind(self, tid):
        th = k32.OpenThread(0x0008 | 0x0010, False, tid)       # GET_CONTEXT | SET_CONTEXT
        raw = ctypes.create_string_buffer(1232 + 16)
        addr = (ctypes.addressof(raw) + 15) & ~15
        ctypes.c_uint32.from_address(addr + 0x30).value = 0x100001  # CONTEXT_AMD64 | CONTEXT_CONTROL
        if k32.GetThreadContext(W.HANDLE(th), ctypes.c_void_p(addr)):
            rip = ctypes.c_uint64.from_address(addr + 0xF8)
            rip.value -= 1
            k32.SetThreadContext(W.HANDLE(th), ctypes.c_void_p(addr))
        k32.CloseHandle(W.HANDLE(th))

    def _loop(self):
        if not k32.DebugActiveProcess(self.pid):
            self.res.put(ctypes.get_last_error())
            return
        k32.DebugSetProcessKillOnExit(True)
        self.h = k32.OpenProcess(0x1F0FFF, False, self.pid)
        ev = DEBUG_EVENT()
        announced = False
        while self.alive:
            try:
                c, arg = self.cmd.get_nowait()
                if c == "arm":
                    self.res.put(self._do_arm(arg))
                elif c == "disarm":
                    n = self._do_disarm()
                    h, self.hits = self.hits, []
                    self.res.put({"restored": n, "hits": h})
                elif c == "take":
                    h, self.hits = self.hits, []
                    self.res.put(h)
            except queue.Empty:
                pass
            if not k32.WaitForDebugEvent(ctypes.byref(ev), 20):
                if not announced:
                    announced = True
                    self.res.put(True)
                continue
            cont = DBG_CONTINUE
            if ev.code == EXCEPTION_DEBUG_EVENT:
                code = ctypes.c_uint32.from_buffer(ev.u, 0).value
                addr = ctypes.c_uint64.from_buffer(ev.u, 16).value
                if code == BP and addr in self.armed:
                    self._protect(True)
                    self._write(addr, bytes([self.armed.pop(addr)]))
                    self._protect(False)
                    k32.FlushInstructionCache(self.h, addr, 1)
                    self._rewind(ev.tid)
                    self.hits.append((time.perf_counter_ns(), addr - self.base))
                elif code == BP and addr in self.ever_armed:
                    self._rewind(ev.tid)         # hit raced with a restore: byte is back, rerun it
                    self.hits.append((time.perf_counter_ns(), addr - self.base))
                elif code == BP:
                    pass        # the attach break-in
                else:
                    self.other_exceptions += 1
                    cont = DBG_EXCEPTION_NOT_HANDLED
            elif ev.code in (CREATE_PROCESS, LOAD_DLL):
                hfile = ctypes.c_void_p.from_buffer(ev.u, 0).value
                if hfile:
                    k32.CloseHandle(W.HANDLE(hfile))
            elif ev.code == EXIT_PROCESS:
                self.alive = False
            k32.ContinueDebugEvent(ev.pid, ev.tid, cont)
