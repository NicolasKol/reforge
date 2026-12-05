"""
Builder — builder_synth_v2, one-shot

Reads synthetic build jobs from JSON files, executes them and writes the ELF binaries
plus one build_receipt.json per test case.  The receipt is the only record of a build.

    python worker.py <job.json> [<job.json> ...]     build these jobs
    python worker.py                                 build every job waiting in <ARTIFACTS_PATH>/build_jobs/
    python worker.py --from-dir <source dir> --name <test case> --category <category> [--opt O0 O1 ...]
                                                     build the .c and .h files of a folder (no job file)

A job file holds:
    {"job_id", "name", "files": [{"filename", "content"}], "test_category",
     "optimizations": ["O0", ...], "target": {"optimization", "variant"} | null}
A finished job file is moved to <ARTIFACTS_PATH>/build_jobs/done/.

No git builds. See LOCK_v2.md.
"""
import os
import sys
import json
import logging
from pathlib import Path

from receipt import OptLevel, VariantType
from synthetic_builder import SyntheticBuildJob

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("builder_worker")

JOBS_DIRNAME = "build_jobs"


class BuildWorker:
    """
    Executes synthetic build jobs.  Artifacts and the receipt are written to disk.
    """

    def __init__(
        self,
        workspace_root: str = "/tmp/reforge_builds",
        artifacts_path: str = "/files/artifacts",
    ):
        self.workspace_root = Path(workspace_root)
        self.artifacts_path = Path(artifacts_path)

    # -----------------------------------------------------------------
    # Synthetic build processing
    # -----------------------------------------------------------------

    def process_synthetic_build(self, job_data: dict):
        """
        Process a synthetic build job: build all cells (or single target).
        The receipt is written by the build job itself.
        """
        job_id = job_data["job_id"]
        name = job_data["name"]
        logger.info(f"Starting synthetic build: {name} (job_id={job_id})")

        # Parse optimizations
        opt_list = [OptLevel(o) for o in job_data.get("optimizations", ["O0", "O1", "O2", "O3"])]

        # Parse optional single-target
        target_opt = None
        target_variant = None
        target_data = job_data.get("target")
        if target_data:
            target_opt = OptLevel(target_data["optimization"])
            target_variant = VariantType(target_data["variant"])

        # Create build job
        build_job = SyntheticBuildJob(
            job_id=job_id,
            name=name,
            files=job_data["files"],
            test_category=job_data["test_category"],
            optimizations=opt_list,
            artifacts_dir=self.artifacts_path / "synthetic" / name,
            workspace_dir=self.workspace_root / name,
            timeout=120,
        )

        # Execute
        receipt = build_job.execute(
            target_opt=target_opt,
            target_variant=target_variant,
        )

        # Cleanup workspace
        build_job.cleanup_workspace()

        logger.info(
            f"Synthetic build complete: {name} — "
            f"status={receipt.job.status}, "
            f"cells={len(receipt.builds)}"
        )
        return receipt

    # -----------------------------------------------------------------
    # Job files
    # -----------------------------------------------------------------

    def pending_jobs(self):
        """Job files waiting in <artifacts>/build_jobs/, oldest first."""
        jobs_dir = self.artifacts_path / JOBS_DIRNAME
        if not jobs_dir.is_dir():
            return []
        return sorted(jobs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)

    def run_job_file(self, job_file: Path) -> bool:
        """Build one job file.  Returns True when every built cell succeeded."""
        job = json.loads(job_file.read_text(encoding="utf-8"))
        job_type = job.get("job_type", "synthetic_build")
        if job_type != "synthetic_build":
            logger.warning(f"Unknown job type '{job_type}' in {job_file}, skipping")
            return False
        receipt = self.process_synthetic_build(job)
        jobs_dir = self.artifacts_path / JOBS_DIRNAME
        if job_file.resolve().parent == jobs_dir.resolve():
            done = jobs_dir / "done"
            done.mkdir(exist_ok=True)
            job_file.replace(done / job_file.name)
        return all(c.status.value == "SUCCESS" for c in receipt.builds)


# =============================================================================
# Entry point
# =============================================================================

if __name__ == "__main__":
    worker = BuildWorker(
        workspace_root=os.getenv("BUILDER_WORKSPACE", "/tmp/reforge_builds"),
        artifacts_path=os.getenv("ARTIFACTS_PATH", "/files/artifacts"),
    )
    if "--from-dir" in sys.argv:
        import argparse
        import uuid

        ap = argparse.ArgumentParser()
        ap.add_argument("--from-dir", required=True)
        ap.add_argument("--name", required=True)
        ap.add_argument("--category", required=True)
        ap.add_argument("--opt", nargs="*", default=["O0", "O1", "O2", "O3"], choices=["O0", "O1", "O2", "O3"])
        a = ap.parse_args()
        src = Path(a.from_dir)
        files = [{"filename": p.relative_to(src).as_posix(), "content": p.read_text(encoding="utf-8")}
                 for p in sorted(src.rglob("*")) if p.is_file() and p.suffix in (".c", ".h")]
        if not any(f["filename"].endswith(".c") for f in files):
            logger.error("At least one .c file is required")
            sys.exit(2)
        receipt = worker.process_synthetic_build({"job_id": str(uuid.uuid4()), "job_type": "synthetic_build", "name": a.name,
                                                  "files": files, "test_category": a.category, "language": "c",
                                                  "optimizations": a.opt, "target": None})
        sys.exit(0 if all(c.status.value == "SUCCESS" for c in receipt.builds) else 1)
    job_files = [Path(a) for a in sys.argv[1:]] or worker.pending_jobs()
    if not job_files:
        logger.info("No build job given and none waiting")
        sys.exit(0)
    ok = True
    for jf in job_files:
        try:
            ok = worker.run_job_file(jf) and ok
        except Exception as e:
            logger.error(f"Build job {jf} failed: {e}", exc_info=True)
            ok = False
    sys.exit(0 if ok else 1)
