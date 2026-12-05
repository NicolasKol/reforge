"""
msvc_env.py - the compiler environment of an OpenTTD build, rebuilt the way build_openttd.full_env() built it
(spike build_msvc.make_env + winrt/cppwinrt include dirs), for the toolset and SDK named in the build receipt.
The receipt does not record INCLUDE itself; this reconstruction is recorded in the preprocess receipt and
checked by the cl.exe / c1xx.dll hashes against the build receipt's tool_files.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

from oracle_ts_cpp.common import SDK_ROOT, VS_ROOT, sha256_file


def long_path(p: str) -> str:
    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetLongPathNameW(p, buf, 32768)
    return buf.value if n else p


def env_for(receipt: dict) -> tuple[dict, dict]:
    tc = receipt["toolchain"]
    msvc = VS_ROOT / "VC" / "Tools" / "MSVC" / tc["msvc_toolset_version"]
    sdk = tc["windows_sdk_version"]
    inc = SDK_ROOT / "Include" / sdk
    include = [str(msvc / "include"), str(inc / "ucrt"), str(inc / "um"), str(inc / "shared"),
               str(VS_ROOT / "DIA SDK" / "include")]
    include += [str(inc / d) for d in ("winrt", "cppwinrt") if (inc / d).is_dir()]
    bin_dir = msvc / "bin" / "Hostx64" / "x64"
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    env = {"PATH": os.pathsep.join([str(bin_dir), os.path.join(sysroot, "System32"), sysroot]),
           "INCLUDE": os.pathsep.join(include), "SystemRoot": sysroot, "VSLANG": "1033",
           "TEMP": os.environ.get("TEMP", sysroot + r"\Temp"), "TMP": os.environ.get("TMP", sysroot + r"\Temp")}
    check = {}
    for name in ("cl.exe", "c1xx.dll"):
        got = sha256_file(bin_dir / name)
        want = tc["tool_files"][name]["sha256"]
        check[name] = {"sha256": got, "equals_build_receipt": got == want}
    return env, {"INCLUDE": include, "bin_dir": str(bin_dir), "tool_hash_check": check}
