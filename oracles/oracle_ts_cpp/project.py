"""
project.py - what differs between the MSVC stand-ins for the alignment stages (2a, 2b, 3): where a build lives,
what its compile commands are, which environment and working directory /P needs, and how paths are spelled.

    get("openttd")   CMake + Ninja build; ninja_commands.txt; vcpkg; /FC (absolute #line paths)
    get("godot")     SCons build in a source copy (the build tree); compile_commands.json with relative paths;
                     environment recorded in scons_site.json; no /FC, so #line paths may be relative to the
                     build tree and are resolved against it (the directory the build compiled in)

OpenTTD behaves exactly as the v0.1/v0.2 code did (same TU list, same commands, same environment rule).
Path contract (both sides of the join):
    norm_path(p) = '/' -> '\\', lower-case                                  (unchanged, OpenTTD)
    Godot adds, before norm_path: a relative path is joined to the build tree as the build spelled it
    (receipt source.build_dir, the E: junction path the PDB also records), then os.path.normpath.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from oracle_ts_cpp.common import SDK_ROOT, VS_ROOT, norm_path, sha256_file
from targets.lab import lab


@dataclass
class Project:
    name: str
    lab: Path
    exe_name: str
    pdb_name: str

    # ---------------------------------------------------------------- layout
    def truth_dir(self, rel, cfg) -> Path:
        return self.lab / "truth" / rel / cfg

    def receipt(self, rel, cfg) -> dict:
        return json.loads((self.truth_dir(rel, cfg) / "build_receipt.json").read_text(encoding="utf-8"))

    def build_dir(self, rel, cfg) -> Path:
        return self.lab / "builds" / rel / cfg

    def built_exe_pdb(self, rel, cfg) -> tuple[Path, Path]:
        b = self.build_dir(rel, cfg)
        return b / self.exe_name, b / self.pdb_name

    def src_dir(self, rel, cfg) -> Path:
        return self.lab / "src" / ("%s-%s" % (self.name, rel))

    def project_dirs(self, rel, cfg) -> list[str]:
        return [norm_path(str(self.src_dir(rel, cfg))) + "\\src\\", norm_path(str(self.build_dir(rel, cfg))) + "\\"]

    def vcpkg_dir(self, rel, cfg):
        r = self.receipt(rel, cfg)
        return Path(r.get("dependencies", {}).get("installed_dir") or self.lab / "tools" / "vcpkg_installed")

    def excluded(self, rel, cfg) -> tuple[str, ...]:
        tc = self.receipt(rel, cfg)["toolchain"]
        msvc = VS_ROOT / "VC" / "Tools" / "MSVC" / tc["msvc_toolset_version"]
        ex = [norm_path(str(msvc)) + "\\", norm_path(str(SDK_ROOT)) + "\\"]
        v = self.vcpkg_dir(rel, cfg)
        if v is not None:
            ex.append(norm_path(str(v)) + "\\")
        return tuple(ex) + ("<built-in>", "<command-line>")

    def path_norm(self, p, cwd=None) -> str:
        return norm_path(p)

    def compiland_name(self, name, library, tree) -> str:
        """The compiland's object path as the project-object test reads it."""
        return norm_path(name)

    def origins(self, src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root):
        from oracle_pdb.project import oracle_pilot
        return oracle_pilot.Origins(src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root)

    # ---------------------------------------------------------------- TUs
    def load_tus(self, rel, cfg):
        raise NotImplementedError

    def env(self, rel, cfg):
        raise NotImplementedError

    def p_command(self, t, i_path) -> str:
        raise NotImplementedError

    def cwd(self, rel, cfg, scratch_dir) -> str:
        return str(scratch_dir)


class OpenTTD(Project):
    def load_tus(self, rel, cfg):
        from oracle_ts_cpp import tu_list
        return tu_list.load_tus(rel, cfg)

    def env(self, rel, cfg):
        from oracle_ts_cpp.msvc_env import env_for
        return env_for(self.receipt(rel, cfg))

    def p_command(self, t, i_path):
        from oracle_ts_cpp import tu_list
        return tu_list.p_command(t, i_path)


GODOT_DROP = [r"/Fo\S+", r"/Fd\S+", r"/FS(?=\s|$)", r"/MP\d*(?=\s|$)", r"/showIncludes(?=\s|$)",
              r"/Yu\S*", r"/Yc\S*", r"/Fp\S+"]


class Godot(Project):
    """SCons builds in place: the build tree is a checkout of the tag plus generated files and objects."""

    def build_dir(self, rel, cfg) -> Path:
        bd = self.receipt(rel, cfg).get("source", {}).get("build_dir")
        return Path(bd) if bd else self.lab / "builds" / rel / cfg

    def built_exe_pdb(self, rel, cfg):
        a = self.receipt(rel, cfg)["artifacts"]
        return Path(a["exe"]["built_as"]), Path(a["pdb"]["built_as"])

    def src_dir(self, rel, cfg):
        return self.build_dir(rel, cfg)

    def project_dirs(self, rel, cfg):
        return [norm_path(str(self.build_dir(rel, cfg))) + "\\"]

    def vcpkg_dir(self, rel, cfg):
        return None

    def path_norm(self, p, cwd=None):
        if p and not re.match(r"^[a-zA-Z]:[\\/]|^[\\/]{2}|^<", p) and cwd:
            p = os.path.join(cwd, p)
        if p and not p.startswith("<"):
            p = os.path.normpath(p)
        return norm_path(p)

    def compiland_name(self, name, library, tree):
        return abs_compiland(name, library, tree)

    def origins(self, src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root):
        return godot_origins(src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root)

    def load_tus(self, rel, cfg):
        tdir = self.truth_dir(rel, cfg)
        cc = json.loads((tdir / "compile_commands.json").read_text(encoding="utf-8"))
        comps = json.loads((tdir / "truth" / "pdb_tables.json").read_text(encoding="utf-8"))["compilands"]
        tree = norm_path(str(self.build_dir(rel, cfg))) + "\\"
        by_obj = {norm_path(c["output"]): c for c in cc if c.get("output")}
        tus, unmatched, seen = [], [], set()
        for c in comps:
            n = norm_path(c["name"])
            rel_n = n[len(tree):] if n.startswith(tree) else n
            hit = by_obj.get(rel_n)
            if hit is None:
                if c.get("is_project_object"):
                    unmatched.append(c["name"])
                continue
            if rel_n in seen:
                continue
            seen.add(rel_n)
            tus.append({"object": c["name"], "object_rel": rel_n, "source": hit["file"], "command": hit["command"],
                        "directory": hit["directory"]})
        tus.sort(key=lambda t: t["object_rel"])
        return tus, unmatched

    def env(self, rel, cfg):
        tdir = self.truth_dir(rel, cfg)
        s = json.loads((tdir / "scons_site.json").read_text(encoding="utf-8"))["settings"]
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        env = {k: s[k] for k in ("PATH", "INCLUDE", "LIB", "LIBPATH", "VSLANG") if k in s}
        env.update({"SystemRoot": sysroot, "TEMP": os.environ.get("TEMP", sysroot + r"\Temp"),
                    "TMP": os.environ.get("TMP", sysroot + r"\Temp")})
        tc = self.receipt(rel, cfg)["toolchain"]
        bin_dir = VS_ROOT / "VC" / "Tools" / "MSVC" / tc["msvc_toolset_version"] / "bin" / "Hostx64" / "x64"
        check = {}
        for name in ("cl.exe", "c1xx.dll"):
            got = sha256_file(bin_dir / name)
            check[name] = {"sha256": got, "equals_build_receipt": got == tc["tool_files"][name]["sha256"]}
        self._cl = str(bin_dir / "cl.exe")
        return env, {"INCLUDE": env.get("INCLUDE", "").split(";"), "bin_dir": str(bin_dir), "tool_hash_check": check,
                     "source": "truth/<rel>/<cfg>/scons_site.json settings (the environment SCons compiled with)"}

    def p_command(self, t, i_path):
        cmd = t["command"]
        for pat in GODOT_DROP:
            cmd = re.sub(r"\s" + pat, "", cmd)
        if not cmd.startswith("cl "):
            raise ValueError("unexpected compile command: %r" % cmd[:80])
        # 'cl' as SCons ran it, resolved to the receipt's toolset (env() sets _cl and checks its hash)
        return '"%s"%s /P /Fi"%s"' % (self._cl, cmd[2:], str(i_path))

    def cwd(self, rel, cfg, scratch_dir):
        return str(self.build_dir(rel, cfg))      # relative /I and source paths, as SCons compiled them


def abs_compiland(name, library, tree_prefix):
    """Same rule as bench/lab/godot/pipeline_godot.abs_compiland (adapter godot.1), copied here so that importing
    it does not load godot_compat (which repoints the OpenTTD modules at the Godot lab): SCons compiles with
    relative /Fo, so a relative compiland name whose library lies in the build tree is that tree's object."""
    n, lib = norm_path(name), norm_path(library)
    if n and n != "* linker *" and not re.match(r"^[a-z]:\\|^\\\\", n) and lib.startswith(tree_prefix):
        return tree_prefix + n
    return n


def godot_origins(src_dir, build_dir, vcpkg_installed, toolset_dir, sdk_root):
    """pipeline_godot.GodotOrigins (adapter godot.1), same rule: the project is the build tree, vendored code is
    anything under a thirdparty folder of it, no package manager."""
    from oracle_pdb.project import oracle_pilot

    class GodotOrigins(oracle_pilot.Origins):
        def __init__(self):
            super().__init__(src_dir, build_dir, vcpkg_installed or build_dir, toolset_dir, sdk_root)
            tree = norm_path(str(build_dir)) + "\\"
            self.src, self.build, self.third = tree, tree, tree + "thirdparty\\"
            self.vcpkg = "\0(no package manager)\\"

        def of(self, f, comp_name, comp_lib, first_file, n_rows):
            if comp_name and comp_name != "* Linker *":
                comp_name = abs_compiland(comp_name, comp_lib, self.build)
            o, ev = super().of(f, comp_name, comp_lib, first_file, n_rows)
            if o == "openttd":
                rest = norm_path(first_file)[len(self.src):] if norm_path(first_file).startswith(self.src) else ""
                if "thirdparty\\" in rest:
                    return "vendored_3rdparty", "project object, first line under a thirdparty folder of the tree"
                return "godot", "project object, first line in the build tree outside thirdparty (Godot source or generated)"
            if o == "vendored_3rdparty":
                return o, "project object, first line under thirdparty/"
            return o, ev
    return GodotOrigins()


def get(name: str) -> Project:
    if name == "openttd":
        return OpenTTD("openttd", lab("openttd"), "openttd.exe", "openttd.pdb")
    if name == "godot":
        return Godot("godot", lab("godot"), "godot.exe", "godot.pdb")
    raise KeyError(name)
