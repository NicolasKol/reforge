"""
site_init.py - SCons hook for the Godot stand-in builds (loaded with `scons --site-dir=<this folder>`).

Godot's own SConstruct and SCsub files are not changed.  This hook only replaces how SCons finds the
compiler, because SCons 4.11 does not detect the Visual Studio 18 *Insiders* installation (vswhere
lists it as a prerelease) and has no way to pin toolset 14.44.35207 from Godot's command line:

  * msvc_exists() returns True and get_default_version() returns the version family given in the JSON
    file (Godot's get_tools() calls both before loading the msvc tools);
  * before the msvc/mslink/mslib tools load, MSVC_USE_SETTINGS is set to the exact environment (PATH,
    INCLUDE, LIB, LIBPATH) that the pilot's toolchain locator (win_arm_spike/build_msvc.py) computed for
    the requested toolset, so SCons never runs vcvarsall.bat;
  * after mslink loads, LINK is replaced by the memory-gated wrapper named in the JSON file (it waits
    for free memory, may swap /LTCG for /LTCG:INCREMENTAL, then runs the toolset's link.exe unchanged).

The JSON file is named by the environment variable REFORGE_GODOT_SCONS_JSON (written by build_godot.py).
"""
import json
import os

import SCons.Environment
import SCons.Tool.MSCommon as _msc
import SCons.Tool.MSCommon.vc as _vc

_CFG = json.load(open(os.environ["REFORGE_GODOT_SCONS_JSON"], encoding="utf-8"))


def _msvc_exists(env=None, version=None):
    return True


def _get_default_version(env):
    return _CFG["msvc_version_family"]


_msc.msvc_exists = _msvc_exists
_vc.msvc_exists = _msvc_exists
_vc.get_default_version = _get_default_version

_orig_tool = SCons.Environment.Base.Tool


def _tool(self, tool, *args, **kw):
    name = tool if isinstance(tool, str) else getattr(tool, "name", None)
    if name in ("msvc", "mslink", "mslib", "masm"):
        self["MSVC_USE_SETTINGS"] = _CFG["settings"]
    r = _orig_tool(self, tool, *args, **kw)
    if name == "mslink" and _CFG.get("link"):
        self["LINK"] = _CFG["link"]
    if name in ("msvc", "mslink", "mslib"):
        tb = _CFG["settings"]["PATH"].split(os.pathsep)[0].lower()
        envpath = str(self["ENV"].get("PATH", "")).lower()
        print("[reforge site_init] after tool %s: toolset bin first on ENV PATH: %s; INCLUDE set: %s" % (
            name, envpath.startswith(tb), bool(self["ENV"].get("INCLUDE"))))
    return r


SCons.Environment.Base.Tool = _tool

# Recorded deviation (LTCG heads-up ladder, step 1): compile the named units without /GL.  Godot's
# add_source_files() calls env.Object(path) once per file, so the override is applied per call: when a
# source path ends with one of the given suffixes, that call gets CCFLAGS/CXXFLAGS with /GL removed.
# Every other unit is compiled exactly as before.  Each hit is printed to the build log.
_NO_GL = [s.replace("\\", "/").lower() for s in _CFG.get("no_gl_units") or []]
if _NO_GL:
    import SCons.Builder

    _orig_call = SCons.Builder.BuilderBase.__call__

    def _src_names(source, env):
        # absolute source paths: SCsub files pass names relative to their own folder ("variant.cpp")
        out = []
        for s in (source if isinstance(source, (list, tuple)) else [source]):
            try:
                n = (env.File(s) if isinstance(s, str) else s).srcnode().get_abspath()
            except Exception:
                n = str(s)
            out.append("/" + n.replace("\\", "/").lower().lstrip("/"))
        return out

    def _call(self, env, target=None, source=None, *a, **kw):
        try:   # the object builders are CompositeBuilder proxies, so match by output suffix, not identity
            is_obj = self.get_suffix(env) in (env.subst("$OBJSUFFIX"), env.subst("$SHOBJSUFFIX"))
        except Exception:
            is_obj = False
        names = _src_names(source, env) if is_obj and source is not None else []
        if any(n.endswith("/" + suf.lstrip("/")) for n in names for suf in _NO_GL):
            for key in ("CCFLAGS", "CXXFLAGS"):
                cur = kw.get(key, env.get(key, []))
                cur = cur.split() if isinstance(cur, str) else list(cur)
                kw[key] = [f for f in cur if str(f).upper() != "/GL"]
            print("[reforge site_init] no /GL for %s (recorded deviation)" % names, flush=True)
        return _orig_call(self, env, target, source, *a, **kw)

    SCons.Builder.BuilderBase.__call__ = _call

print("[reforge site_init] msvc settings from %s (toolset bin %s), LINK=%s" % (
    os.environ["REFORGE_GODOT_SCONS_JSON"], _CFG["settings"]["PATH"].split(os.pathsep)[0], _CFG.get("link")))
