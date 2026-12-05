"""Read-only view of another process's memory (Windows, ctypes).

Only PROCESS_QUERY_INFORMATION | PROCESS_VM_READ is requested, so nothing here can write
to the target. Regions are classified from what the OS reports (VirtualQueryEx type,
module list, thread environment blocks), never from symbols.
"""
from __future__ import annotations

import ctypes
import os
import struct
from ctypes import wintypes as W
from dataclasses import dataclass, field

import numpy as np

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")

PROCESS_QUERY_INFORMATION, PROCESS_VM_READ = 0x0400, 0x0010
THREAD_QUERY_INFORMATION = 0x0040
MEM_COMMIT, MEM_IMAGE, MEM_MAPPED, MEM_PRIVATE = 0x1000, 0x1000000, 0x40000, 0x20000
WRITABLE = {0x04, 0x08, 0x40, 0x80}   # RW, WRITECOPY, ERW, EWC
PAGE_GUARD = 0x100


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_uint64), ("AllocationBase", ctypes.c_uint64),
                ("AllocationProtect", W.DWORD), ("PartitionId", W.WORD), ("_a", W.WORD),
                ("RegionSize", ctypes.c_uint64), ("State", W.DWORD), ("Protect", W.DWORD),
                ("Type", W.DWORD), ("_b", W.DWORD)]


class MODINFO(ctypes.Structure):
    _fields_ = [("lpBaseOfDll", ctypes.c_void_p), ("SizeOfImage", W.DWORD), ("EntryPoint", ctypes.c_void_p)]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ThreadID", W.DWORD),
                ("th32OwnerProcessID", W.DWORD), ("tpBasePri", W.LONG), ("tpDeltaPri", W.LONG),
                ("dwFlags", W.DWORD)]


class TBI(ctypes.Structure):
    _fields_ = [("ExitStatus", W.LONG), ("TebBaseAddress", ctypes.c_void_p),
                ("UniqueProcess", ctypes.c_void_p), ("UniqueThread", ctypes.c_void_p),
                ("AffinityMask", ctypes.c_void_p), ("Priority", W.LONG), ("BasePriority", W.LONG)]


k32.VirtualQueryEx.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.ReadProcessMemory.argtypes = [W.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t,
                                  ctypes.POINTER(ctypes.c_size_t)]
k32.OpenProcess.restype = W.HANDLE
k32.OpenThread.restype = W.HANDLE
k32.CreateToolhelp32Snapshot.restype = W.HANDLE


@dataclass
class Region:
    base: int
    size: int
    protect: int
    mtype: int
    alloc_base: int
    cls: str = "private"          # image:<module> | heap | stack | mapped | private
    module: str | None = None
    module_base: int | None = None

    @property
    def key(self):
        return self.base

    def to_json(self):
        return {"base": self.base, "size": self.size, "protect": self.protect, "type": self.mtype,
                "alloc_base": self.alloc_base, "cls": self.cls, "module": self.module,
                "module_base": self.module_base}


class ProcMem:
    def __init__(self, pid: int):
        self.pid = pid
        self.h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not self.h:
            raise OSError(ctypes.get_last_error(), "OpenProcess failed")
        self.read_failures = 0

    def close(self):
        if self.h:
            k32.CloseHandle(self.h)
            self.h = None

    # ---- OS facts
    def modules(self):
        arr = (ctypes.c_void_p * 1024)()
        need = W.DWORD()
        psapi.EnumProcessModulesEx(self.h, arr, ctypes.sizeof(arr), ctypes.byref(need), 3)
        out = []
        for i in range(need.value // ctypes.sizeof(ctypes.c_void_p)):
            mi = MODINFO()
            psapi.GetModuleInformation(self.h, ctypes.c_void_p(arr[i]), ctypes.byref(mi), ctypes.sizeof(mi))
            name = ctypes.create_unicode_buffer(520)
            psapi.GetModuleFileNameExW(self.h, ctypes.c_void_p(arr[i]), name, 520)
            out.append((mi.lpBaseOfDll, mi.SizeOfImage, name.value))
        return out

    def stack_alloc_bases(self):
        """Allocation bases of thread stacks, from each thread's TEB (NT_TIB StackBase)."""
        snap = k32.CreateToolhelp32Snapshot(0x4, 0)
        te = THREADENTRY32()
        te.dwSize = ctypes.sizeof(te)
        bases = set()
        ok = k32.Thread32First(snap, ctypes.byref(te))
        while ok:
            if te.th32OwnerProcessID == self.pid:
                th = k32.OpenThread(THREAD_QUERY_INFORMATION, False, te.th32ThreadID)
                if th:
                    tbi = TBI()
                    if ntdll.NtQueryInformationThread(W.HANDLE(th), 0, ctypes.byref(tbi), ctypes.sizeof(tbi), None) == 0 and tbi.TebBaseAddress:
                        tib = self.read(tbi.TebBaseAddress, 0x18)
                        if tib:
                            stack_base = struct.unpack_from("<Q", tib, 8)[0]
                            mbi = MBI()
                            if k32.VirtualQueryEx(self.h, stack_base - 1, ctypes.byref(mbi), ctypes.sizeof(mbi)):
                                bases.add(mbi.AllocationBase)
                    k32.CloseHandle(th)
            ok = k32.Thread32Next(snap, ctypes.byref(te))
        k32.CloseHandle(snap)
        return bases

    def regions(self, classify: bool = True):
        out, addr = [], 0
        mbi = MBI()
        while addr < 0x7FFFFFFF0000 and k32.VirtualQueryEx(self.h, addr, ctypes.byref(mbi), ctypes.sizeof(mbi)):
            if mbi.State == MEM_COMMIT and (mbi.Protect & 0xFF) in WRITABLE and not (mbi.Protect & PAGE_GUARD):
                out.append(Region(mbi.BaseAddress, mbi.RegionSize, mbi.Protect, mbi.Type, mbi.AllocationBase))
            addr = mbi.BaseAddress + mbi.RegionSize
        if classify:
            mods = self.modules()
            stacks = self.stack_alloc_bases()
            for r in out:
                if r.mtype == MEM_IMAGE:
                    for b, s, n in mods:
                        if b <= r.base < b + s:
                            r.cls, r.module, r.module_base = "image", os.path.basename(n).lower(), b
                            break
                    else:
                        r.cls = "image"
                elif r.mtype == MEM_MAPPED:
                    r.cls = "mapped"
                elif r.alloc_base in stacks:
                    r.cls = "stack"
                else:
                    r.cls = "heap"     # private committed RW memory that is not a stack
        return out

    # ---- reading
    def read(self, addr: int, size: int) -> bytes | None:
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, addr, buf, size, ctypes.byref(got)) or got.value != size:
            self.read_failures += 1
            return None
        return buf.raw

    def read_into(self, addr: int, arr: np.ndarray) -> bool:
        got = ctypes.c_size_t()
        ok = k32.ReadProcessMemory(self.h, addr, arr.ctypes.data, arr.nbytes, ctypes.byref(got))
        if not ok or got.value != arr.nbytes:
            self.read_failures += 1
            return False
        return True
