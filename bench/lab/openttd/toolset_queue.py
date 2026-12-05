"""
toolset_queue.py - the 14.44 / 16.0-RC1 / incremental-LTCG extension of the pilot, one step at a time.

    python toolset_queue.py [--from N] [--only build|breakpad|pipeline]
Every step is its own process (memory is returned between steps), waits for free memory first (the
agreed cap: one build or pool at a time, at most 4 workers), and is logged to
<lab>/truth/toolset_queue.log with its exit code.  A failed step is reported, not retried.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
from targets.binary.pe_x64_msvc.openttd import build_openttd  # noqa: E402
from targets.binary.pe_x64_msvc.common import memwatch  # noqa: E402

LAB = build_openttd.LAB
PY = sys.executable
LOG = LAB / "truth" / "toolset_queue.log"
NEED_MB = 6000

BUILDS = [("15.3", "P", "14.44"), ("15.2", "P", "14.44"),
          ("15.3", "noltcg", "14.44"), ("15.3", "noicf", "14.44"), ("15.3", "Od", "14.44"),
          ("15.2", "noltcg", "14.44"), ("15.2", "noicf", "14.44"), ("15.2", "Od", "14.44"),
          ("16.0-RC1", "P", None), ("16.0-RC1", "P", "14.44"),
          ("15.3", "Piltcg", "14.44")]


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def gate(need_mb=NEED_MB):
    ok, waited, m = memwatch.wait_for_memory(need_mb, need_mb, 12 * 3600, poll_s=60)
    log("memory gate: ok=%s waited=%ss %s" % (ok, waited, m))
    return ok


def breakpad_test():
    """Does the baseline's breakpad (2023-06-01#2) compile with 14.44?  OpenTTD 15.x's own baseline,
    breakpad alone, 14.44 triplet overlay, scratch installed tree."""
    d = LAB / "tools" / "breakpad_test_msvc14.44"
    d.mkdir(parents=True, exist_ok=True)
    src = json.loads((LAB / "src" / "openttd-15.3" / "vcpkg.json").read_text(encoding="utf-8"))
    (d / "vcpkg.json").write_text(json.dumps({"dependencies": [{"name": "breakpad"}], "builtin-baseline": src["builtin-baseline"]}, indent=1),
                                  encoding="utf-8")
    overlay = build_openttd.triplet_overlay("14.44")
    tc = build_openttd.build_msvc.locate_toolchain()
    env = build_openttd.full_env(tc)
    env["VCPKG_MAX_CONCURRENCY"] = "4"
    cmd = [str(LAB / "tools" / "vcpkg" / "vcpkg.exe"), "install", "--triplet", build_openttd.TRIPLET,
           "--overlay-triplets=" + str(overlay), "--x-install-root=" + str(d / "installed"), "--x-manifest-root=" + str(d)]
    sampler = memwatch.Sampler(["cl.exe", "link.exe", "vcpkg.exe", "cmake.exe", "ninja.exe"]).start()
    with open(d / "install.log", "w", encoding="utf-8", errors="replace") as f:
        r = subprocess.run(cmd, cwd=str(d), env=env, stdout=f, stderr=subprocess.STDOUT, text=True)
    mem = sampler.stop()
    text = (d / "install.log").read_text(encoding="utf-8", errors="replace")
    res = {"command": subprocess.list2cmdline(cmd), "exit_code": r.returncode, "memory": mem,
           "breakpad_version_line": next((ln for ln in text.splitlines() if "breakpad:" in ln and "@" in ln), None),
           "stdext_error_seen": "stdext" in text and "error" in text.lower(),
           # which port failed: 'atl' means breakpad itself was never compiled, so the stdext question is open
           "failed_ports": sorted({ln.split("building ", 1)[1].split(" failed", 1)[0] for ln in text.splitlines()
                                   if ln.startswith("error: building ") and " failed" in ln})}
    (d / "result.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    log("breakpad test: exit %s, failed ports %s, stdext error seen %s, %s" % (r.returncode, res["failed_ports"], res["stdext_error_seen"], res["breakpad_version_line"]))


STATUS = LAB / "truth" / "toolset_queue_status.md"
DEVIATIONS = ("Pnogl1", "Piltcg", "Pcg1")   # smallest first (coordinator 2026-11-30)
GAME_RELEASES = ("15.3", "15.2", "16.0-RC1")


def status(msg):
    STATUS.write_text("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M"), msg), encoding="utf-8")
    log("STATUS " + msg)


def receipt_status(rel, cfg, ts="14.44"):
    rc = LAB / "truth" / rel / (cfg + build_openttd.toolset_suffix(ts)) / "build_receipt.json"
    return json.loads(rc.read_text(encoding="utf-8")).get("status") if rc.is_file() else None


def procs_alive(pattern):
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '%s' -and $_.CommandLine -notmatch 'Get-CimInstance' } | Measure-Object).Count" % pattern],
                       capture_output=True, text=True)
    try:
        return int(r.stdout.strip() or 0)
    except ValueError:
        return 0


def nogl_applied(rel):
    """Pnogl1 counts only if /GL- really lands on win32_main.cpp in the generated build file."""
    bn = LAB / "builds" / rel / "Pnogl1-msvc14.44" / "build.ninja"
    if not bn.is_file():
        return None
    lines = bn.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("build ") and "win32_main.cpp.obj" in ln.split(":")[0]:
            block = []
            for nxt in lines[i + 1:]:
                if not nxt.startswith(" "):
                    break
                block.append(nxt)
            flags = " ".join(b for b in block if b.strip().startswith("FLAGS"))
            return "/GL-" in flags
    return None


def build_cmd(args, rel, cfg, ts="14.44"):
    return [PY, "-X", "utf8", str(HERE.parents[2] / "targets" / "binary" / "pe_x64_msvc" / "openttd" / "build_openttd.py"), "--release", rel, "--config", cfg, "--jobs", str(args.jobs),
            "--mem-gate", "--mem-need-mb", str(args.compile_need_mb), "--mem-need-link-mb", str(args.link_need_mb), "--drop-objects",
            "--toolset", ts] + (["--mem-need-link-commit-mb", str(args.link_commit_need_mb)] if args.link_commit_need_mb else [])


def build_until_decided(args, rel, cfg, tries=6):
    """Build until the receipt says SUCCESS or BUILD_FAILED; a NOT_ENOUGH_MEMORY receipt (gate timed out) is retried."""
    st = receipt_status(rel, cfg)
    n = 0
    while st not in ("SUCCESS", "BUILD_FAILED", "CONFIGURE_FAILED") or (st == "CONFIGURE_FAILED" and n == 0 and is_stale(rel, cfg)):
        if n >= tries:
            log("build %s %s-msvc14.44: still %s after %d tries; giving up" % (rel, cfg, st, n))
            break
        n += 1
        status("building %s %s-msvc14.44 (try %d)" % (rel, cfg, n))
        run_step("build %s %s-msvc14.44 try %d" % (rel, cfg, n), build_cmd(args, rel, cfg))
        st = receipt_status(rel, cfg)
    return st


def is_stale(rel, cfg):
    rc = LAB / "truth" / rel / (cfg + "-msvc14.44") / "build_receipt.json"
    return rc.is_file() and rc.stat().st_mtime < time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))


def run_step(name, cmd):
    t0 = time.time()
    r = subprocess.run(cmd, cwd=str(HERE), capture_output=True, text=True, errors="replace")
    tail = [ln for ln in (r.stdout + r.stderr).splitlines() if ln.strip()][-3:]
    log("%s: exit %s in %.0f s | %s" % (name, r.returncode, time.time() - t0, " || ".join(t[:200] for t in tail)))
    if r.returncode in (0xC0000142, -1073741502):
        log("%s: child process failed to start (0xC0000142); stopping" % name)
        raise SystemExit(4)
    return r.returncode


def deviations(args):
    """Overnight lane (coordinator 2026-11-30): diagnostic link once, then the deviations smallest first on 15.3,
    then the game-like configuration with the first deviation that links, for 15.2, 15.3 and 16.0-RC1, with their
    pipelines and the analyst hand-over.  One process, so other sessions see the queue until it is truly done."""
    # 1. the high-headroom diagnostic link, once, for the record
    while procs_alive("ice_diag\\.py"):
        status("waiting for the running ice_diag.py diagnostic link (needs 12.3 GB free and 14 GB commit headroom)")
        time.sleep(60)
    ice = LAB / "truth" / "15.3" / "P-msvc14.44" / "ice_repro.json"
    runs = json.loads(ice.read_text(encoding="utf-8"))["runs"] if ice.is_file() else []
    if not runs:
        # for the record only (coordinator: the out-of-memory question is answered by the receipts); wait at most
        # 2 h for 14 GB commit headroom, then record the attempt as skipped and go on to the deviations
        status("running the diagnostic link (ice_diag.py, 15.3 P-msvc14.44; waits up to 2 h for 12.3 GB free, 14 GB commit headroom)")
        run_step("ice_diag 15.3 P", [PY, "-X", "utf8", str(HERE / "ice_diag.py"), "--release", "15.3", "--config", "P", "--runs", "1",
                                    "--need-mb", "12300", "--commit-need-mb", "14000", "--max-wait-s", "7200"])
        runs = json.loads(ice.read_text(encoding="utf-8"))["runs"] if ice.is_file() else []
    linked = any(r.get("exit_code") == 0 and r.get("exe_written") for r in runs)
    log("diagnostic link: %s" % ("LINKED (memory artefact?)" if linked else
                                   "skipped, gate not met within 2 h" if runs and all("skipped" in r for r in runs) else "failed again"))
    # 2. deviations, smallest first, on 15.3
    chosen = None
    for cfg in DEVIATIONS:
        st = build_until_decided(args, "15.3", cfg)
        ok = st == "SUCCESS"
        if ok and cfg == "Pnogl1" and nogl_applied("15.3") is False:
            log("deviation Pnogl1 linked but /GL- is not on win32_main.cpp in build.ninja: not counted")
            ok = False
        log("deviation %s on 15.3: %s" % (cfg, st))
        if ok:
            chosen = cfg
            break
    if not chosen:
        status("no deviation linked with 14.44; noltcg copies stay the only 14.44 analyst copies; queue done")
        log("queue done (deviations)")
        return 0
    # 3. the game-like configuration with that deviation for the other releases, then pipelines
    for rel in GAME_RELEASES:
        build_until_decided(args, rel, chosen)
    for rel in GAME_RELEASES:
        cfgdir = chosen + "-msvc14.44"
        if receipt_status(rel, chosen) == "SUCCESS" and not (LAB / "truth" / rel / cfgdir / "claims" / "grades.json").is_file():
            status("pipeline %s %s (oracle, cross-checks, claims, grades)" % (rel, cfgdir))
            run_step("pipeline %s %s" % (rel, cfgdir),
                     [PY, "-X", "utf8", str(HERE / "run_pilot.py"), "--releases", rel, "--configs", cfgdir, "--drop-raw-dump",
                      "--mem-need-mb", str(args.stage_need_mb), "--stages", "oracle", "totals", "claims", "crosscheck", "grade"])
    # 4. analyst copies
    status("publishing analyst copies (handover_toolset.py)")
    run_step("handover_toolset", [PY, "-X", "utf8", str(HERE / "handover_toolset.py")])
    done = {rel: receipt_status(rel, chosen) for rel in GAME_RELEASES}
    status("deviations lane done: chosen %s, builds %s; analyst copies published; queue done" % (chosen, done))
    log("queue done (deviations)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", type=int, default=0)
    ap.add_argument("--only", choices=("build", "breakpad", "pipeline"))
    ap.add_argument("--lane", choices=("build", "pipeline", "deviations"),
                    help="two lanes side by side: 'build' = breakpad test + builds one at a time; 'pipeline' = the truth "
                         "pipeline of each build as soon as that build has written a fresh receipt")
    ap.add_argument("--jobs", type=int, default=4, help="compiler processes per build")
    ap.add_argument("--gate-mb", type=int, default=NEED_MB, help="free physical and commit memory before each step")
    ap.add_argument("--compile-need-mb", type=int, default=NEED_MB, help="free memory the builder waits for before configure")
    ap.add_argument("--retry-failed", action="store_true", help="also re-run builds whose receipt says BUILD_FAILED")
    ap.add_argument("--link-need-mb", type=int, default=NEED_MB, help="free memory the builder waits for before the link")
    # coordinator 2026-12-01 01:10: deviation and game-like links gate on 9 GB physical, commit headroom stays 12.3 GB
    ap.add_argument("--link-commit-need-mb", type=int, default=None,
                    help="commit headroom the builder waits for before the link (default: same as --link-need-mb; floor 10 GB in build_openttd)")
    ap.add_argument("--stage-need-mb", type=int, default=3000, help="free memory run_pilot waits for before each stage")
    args = ap.parse_args()
    if args.lane == "deviations":
        return deviations(args)
    t_start = time.time()
    steps = []
    if args.only in (None, "breakpad") and args.lane in (None, "build"):
        steps.append(("breakpad", None))
    if args.only in (None, "build") and args.lane in (None, "build"):
        steps += [("build", b) for b in BUILDS]
    if args.only in (None, "pipeline") and args.lane in (None, "pipeline"):
        steps += [("pipeline", b) for b in BUILDS]
    for i, (kind, b) in enumerate(steps):
        if i < args.start:
            continue
        if kind == "pipeline" and args.lane == "pipeline":
            rel, cfg, ts = b
            tdir = LAB / "truth" / rel / (cfg + build_openttd.toolset_suffix(ts))
            rc = tdir / "build_receipt.json"
            old = json.loads(rc.read_text(encoding="utf-8")).get("status") if rc.is_file() else None
            if old == "BUILD_FAILED" and not args.retry_failed:
                log("step %d %s %s: build failed earlier and is not retried, skipped" % (i, kind, b))
                continue
            if not (tdir / "claims" / "grades.json").is_file():
                # wait for this lane's build: a receipt written after the lane started (old failed receipts exist)
                while not (rc.is_file() and rc.stat().st_mtime > t_start):
                    time.sleep(60)
        if not gate(args.gate_mb):
            log("step %d %s %s: not enough memory after waiting; stopping" % (i, kind, b))
            return 3
        t0 = time.time()
        if kind == "breakpad":
            breakpad_test()
            continue
        rel, cfg, ts = b
        # never redo finished work: a rebuild changes the exe hash (find_version relinks) and so would
        # invalidate published analyst copies; a finished pipeline has its grades
        tdir = LAB / "truth" / rel / (cfg + build_openttd.toolset_suffix(ts))
        rc = tdir / "build_receipt.json"
        status = json.loads(rc.read_text(encoding="utf-8")).get("status") if rc.is_file() else None
        built = status == "SUCCESS"
        if (kind == "build" and built) or (kind != "build" and (tdir / "claims" / "grades.json").is_file()):
            log("step %d %s %s: already done, skipped" % (i, kind, b))
            continue
        # a build that failed in compile or link is evidence (the 14.44 C1001 logs); it is retried only on request,
        # by ice_diag.py or a deviation config, never by a resumed queue (2026-11-30: a resume overwrote 15.3 P's log)
        if status == "BUILD_FAILED" and not args.retry_failed:
            log("step %d %s %s: failed earlier (BUILD_FAILED), kept as evidence, skipped" % (i, kind, b))
            continue
        if kind == "build":
            cmd = [PY, "-X", "utf8", str(HERE.parents[2] / "targets" / "binary" / "pe_x64_msvc" / "openttd" / "build_openttd.py"), "--release", rel, "--config", cfg, "--jobs", str(args.jobs),
                   "--mem-gate", "--mem-need-mb", str(args.compile_need_mb), "--mem-need-link-mb", str(args.link_need_mb), "--drop-objects"] + (["--toolset", ts] if ts else [])
        else:
            cfgdir = cfg + build_openttd.toolset_suffix(ts)
            cmd = [PY, "-X", "utf8", str(HERE / "run_pilot.py"), "--releases", rel, "--configs", cfgdir, "--drop-raw-dump",
                   "--mem-need-mb", str(args.stage_need_mb), "--stages", "oracle", "totals", "claims", "crosscheck", "grade"]
        r = subprocess.run(cmd, cwd=str(HERE), capture_output=True, text=True, errors="replace")
        tail = [ln for ln in (r.stdout + r.stderr).splitlines() if ln.strip()][-3:]
        log("step %d %s %s: exit %s in %.0f s | %s" % (i, kind, b, r.returncode, time.time() - t0, " || ".join(t[:200] for t in tail)))
        if r.returncode in (0xC0000142, -1073741502):
            # STATUS_DLL_INIT_FAILED: the child could not even start (seen when the desktop app shut down);
            # stop instead of running through every remaining step in no time
            log("step %d: child process failed to start (0xC0000142); stopping the queue" % i)
            return 4
    log("queue done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
