"""Write the scores file of a lab dataset: the stored scores as published, or a rescoring.

Reads an exported bundle (public/data/<id>.json) and the stored
scored_results.jsonl files of the pipeline's artifact tree, and writes
public/data/<id>.scores.json plus public/data/scores-index.json. The schema is
src/core/scores.ts; every statistic a chart needs is computed here, so the
browser computes none.

Two kinds, chosen from the bundle's dataset kind:

  stored-as-published  (published-artifacts)  every stored score verbatim, with
      the tier of the experiment the prediction was collected in and the stored
      metadata.stable_key, exactly as the thesis notebook used them. Nothing is
      corrected; the known defects are counted and written into the notes.
  rescored             (anything else)        every stored prediction scored
      again with the pipeline scorer against the ground-truth name of the
      bundle's row for (test_case, opt, dwarf_function_id); tier and stable key
      are that row's. A prediction whose row has no name or no tier is listed
      as unscorable, not scored.

The scorer is data/scoring.py of the pipeline repo, imported from there and
never copied. The statistics are ports of RESULTS_thesis_figures.ipynb
(cells 1, 7, 8, 10, 14), TEST_thesis_analysis.ipynb (cells 12, 19) and
TEST_case_analysis.ipynb (cell 18): same method, seed and resample count.

Nothing is written unless two checks hold on all rows: the imported scorer
reproduces every stored score from the stored names, and the bundle's
predictions are the stored predictions. The pipeline repo and the artifact
tree are only read (no bytecode is written there either).

usage: python -B tools/rescore.py [--dataset <id> ...] [--data-dir <dir>] [--out-dir <dir>]
                                  [--repo <pipeline repo>] [--artifact-root <dir>] [--kind <kind>]
"""
from __future__ import annotations

import sys

# The scorer is imported from the pipeline repo, which must stay untouched:
# no __pycache__ there, whether or not the interpreter was started with -B.
sys.dont_write_bytecode = True

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any

try:
    import numpy as np
    import pandas as pd
    import scipy
    from scipy import stats
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        f"rescore.py needs numpy, pandas and scipy ({exc}). Run it with a Python that has them "
        "(the review venv works: journal_work/review/.venv/Scripts/python.exe), "
        "or point REFORGE_LAB_PYTHON at one for `npm run rescore`."
    )

SCORES_SCHEMA_VERSION = 1
RESCORE_VERSION = "0.1.0"

LAB = Path(__file__).resolve().parent.parent


def from_lab(recorded: str | Path) -> Path:
    """A path as a bundle records it: relative to the lab folder (older bundles: absolute)."""
    p = Path(recorded)
    return p if p.is_absolute() else LAB / p


def rel_to_lab(p: Path) -> str:
    """A path as this tool records it: relative to the lab folder, never absolute."""
    try:
        return Path(os.path.relpath(p, LAB)).as_posix()
    except ValueError:  # another drive has no relative path: keep the name only
        return p.name

LEVELS = ["O0", "O1", "O2", "O3"]
TIERS = ["GOLD", "SILVER", "BRONZE"]
KIND_STORED = "stored-as-published"
KIND_RESCORED = "rescored"

# Display labels of the thesis notebook (RESULTS_thesis_figures.ipynb, cell 1:
# _PRETTY over data/experiments.py THESIS_MODELS). A model not listed here is
# labelled with its id, as the notebook's MODEL_LABELS.get(model, model) does.
MODEL_LABELS = {
    "openai/gpt-4o-mini": "GPT-4o mini",
    "deepseek/deepseek-chat-v3-0324": "DeepSeek V3",
    "anthropic/claude-sonnet-4.5": "Claude Sonnet 4.5",
    "meta-llama/llama-3.1-70b-instruct": "Llama-3.1 70B",
    "deepseek/deepseek-r1-0528": "DeepSeek R1",
    "qwen/qwen3-coder": "Qwen3 Coder",
    "openai/gpt-5.1": "GPT-5.1",
}

N_BOOT = 10_000  # notebook: N_BOOT
BOOT_SEED = 42  # notebook: np.random.default_rng(42) inside bootstrap_ci
BOOT_INTERVAL = 0.95
EPS = 1e-12  # notebook (TEST_thesis_analysis, cell 19): float-zero tolerance for the paired counts

# Paired cohorts. "all_levels" is the notebook's (cell 8); "o0_o3" is the one
# the paper's text describes and the review's preview used.
COHORTS = {"all_levels": LEVELS, "o0_o3": ["O0", "O3"]}

EXPERIMENT_ID = re.compile(r"bench_(?P<slug>.+)_(?P<tier>gold|silver|bronze)_(?P<opt>O[0-3])_L\d+_topk\d+")

REASON_NO_ROW = "no_function_row"
REASON_NO_NAME = "no_ground_truth_name"
REASON_NO_TIER = "no_tier"


# ── Small helpers ───────────────────────────────────────────────────────────


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, value: Any, *, indent: int | None = None) -> None:
    # allow_nan=False: a NaN in a scores file means a statistic was computed on
    # nothing and must be an explicit null, not an invalid JSON token. Serialise
    # first, so a failure leaves the previous file intact.
    if indent is None:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    else:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def num(value: Any) -> float | None:
    """A finite float, or None (JSON null) for NaN and infinities."""
    v = float(value)
    return v if math.isfinite(v) else None


def has_name(name: Any) -> bool:
    return isinstance(name, str) and name.strip() != ""


def function_key(test_case: str, opt: str, dwarf_function_id: str) -> str:
    return f"{test_case}|{opt}|{dwarf_function_id}"


def git(repo: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        return None
    return r.stdout if r.returncode == 0 else None


# ── Inputs ──────────────────────────────────────────────────────────────────


def need(row: dict, field: str, types: tuple, where: str) -> Any:
    value = row.get(field)
    if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
        raise SystemExit(f"{where}.{field}: expected {'/'.join(t.__name__ for t in types)}, got {value!r}")
    return value


def stored_row(raw: Any, directory: str, where: str) -> dict:
    """The fields of one scored_results.jsonl row this tool reads; stops on any other shape."""
    if not isinstance(raw, dict):
        raise SystemExit(f"{where}: row is not an object")
    experiment_id = need(raw, "experiment_id", (str,), where)
    if experiment_id != directory:
        raise SystemExit(f"{where}: experiment_id {experiment_id!r} does not match its directory {directory!r}")
    m = EXPERIMENT_ID.fullmatch(experiment_id)
    if not m:
        raise SystemExit(f"{where}: experiment id {experiment_id!r} is not bench_<model>_<tier>_<opt>_L<n>_topk<k>")
    opt = need(raw, "opt", (str,), where)
    if opt != m["opt"]:
        raise SystemExit(f"{where}: row opt {opt!r} differs from the experiment's {m['opt']!r}")
    meta = need(raw, "metadata", (dict,), where)
    predictions = meta.get("predictions")
    if not isinstance(predictions, list) or not predictions or not all(
        isinstance(p, dict) and isinstance(p.get("name"), str) for p in predictions
    ):
        raise SystemExit(f"{where}.metadata.predictions: expected a non-empty list of {{name, ...}}")
    ground_truth = raw.get("ground_truth_name")
    if ground_truth is not None and not isinstance(ground_truth, str):
        raise SystemExit(f"{where}.ground_truth_name: expected a string or null, got {ground_truth!r}")
    stable_key = meta.get("stable_key", "")
    if stable_key is None:
        stable_key = ""
    if not isinstance(stable_key, str):
        raise SystemExit(f"{where}.metadata.stable_key: expected a string, got {stable_key!r}")
    test_case = need(raw, "test_case", (str,), where)
    dwarf_function_id = need(raw, "dwarf_function_id", (str,), where)
    return {
        "where": where,
        "experiment_id": experiment_id,
        "slug": m["slug"],
        "experiment_tier": m["tier"].upper(),
        "opt": opt,
        "test_case": test_case,
        "key": function_key(test_case, opt, dwarf_function_id),
        "model": need(raw, "model", (str,), where),
        "predicted_name": need(raw, "predicted_name", (str,), where),
        "ground_truth_name": ground_truth or "",
        "predictions": predictions,
        "parse_ok": meta.get("parse_ok"),
        "stable_key": stable_key,
        "metadata_tier": meta.get("confidence_tier"),
        # The stored scores. The top-k fields are required: every experiment of
        # the benchmark asked for three candidates.
        "token_f1": float(need(raw, "token_f1", (int, float), where)),
        "exact_match_norm": need(raw, "exact_match_norm", (bool,), where),
        "token_f1_topk": float(need(raw, "token_f1_topk", (int, float), where)),
        "exact_match_topk": need(raw, "exact_match_topk", (bool,), where),
        "best_candidate_index": need(raw, "best_candidate_index", (int,), where),
        "topk_uplift": float(need(raw, "topk_uplift", (int, float), where)),
    }


def read_stored(artifact_root: Path) -> tuple[list[dict], dict]:
    """All stored scored predictions, in the order the notebook loads them per model."""
    llm = artifact_root / "results" / "llm"
    if not llm.is_dir():
        raise SystemExit(f"{llm} is not a directory: no stored predictions to read")
    rows: list[dict] = []
    digest = hashlib.sha256()
    experiments = 0
    without_scores: list[str] = []
    for directory in sorted(p for p in llm.iterdir() if p.is_dir()):
        file = directory / "scored_results.jsonl"
        if not file.exists():
            without_scores.append(directory.name)
            continue
        raw = file.read_bytes()
        digest.update(directory.name.encode("utf-8") + b"\0" + hashlib.sha256(raw).hexdigest().encode("ascii") + b"\n")
        experiments += 1
        for i, line in enumerate(raw.decode("utf-8").split("\n"), 1):
            line = line.strip()
            if line:
                rows.append(stored_row(json.loads(line), directory.name, f"{file}:{i}"))
    if not rows:
        raise SystemExit(f"{llm} holds no scored_results.jsonl rows")

    # One model per experiment slug and the reverse: tier, level and model are
    # taken from the experiment id and the row, where the notebook takes them
    # from the API's experiment registry.
    by_slug: dict[str, set[str]] = {}
    for r in rows:
        by_slug.setdefault(r["slug"], set()).add(r["model"])
    ambiguous = {s: sorted(m) for s, m in by_slug.items() if len(m) != 1}
    if ambiguous or len({next(iter(m)) for m in by_slug.values()}) != len(by_slug):
        raise SystemExit(f"experiment slugs and row models are not one-to-one: {ambiguous or by_slug}")

    seen: dict[tuple[str, str], str] = {}
    for r in rows:
        pair = (r["key"], r["model"])
        if pair in seen:
            raise SystemExit(f"{r['where']}: second stored prediction for {pair} (first at {seen[pair]})")
        seen[pair] = r["where"]

    # The notebook appends experiments per model in registry order (tiers
    # GOLD, SILVER, BRONZE x levels O0..O3) and rows in file order. The
    # bootstrap resamples positions, so a model's intervals depend on it.
    rows.sort(key=lambda r: (label_of(r["model"]), TIERS.index(r["experiment_tier"]), LEVELS.index(r["opt"])))
    info = {
        "root": rel_to_lab(artifact_root),
        "experiments": experiments,
        "rows": len(rows),
        "sha256": digest.hexdigest(),
        "experiment_dirs_without_scores": without_scores,
    }
    return rows, info


def label_of(model: str) -> str:
    return MODEL_LABELS.get(model, model)


def import_scorer(repo: Path):
    """data/scoring.py of the pipeline repo, imported from where it lives."""
    scoring_file = repo / "data" / "scoring.py"
    if not scoring_file.is_file():
        raise SystemExit(f"{scoring_file} does not exist: --repo must be the pipeline repo root")
    sys.path.insert(0, str(repo))
    import data.scoring as scoring  # noqa: PLC0415 - the path is only known now

    loaded = Path(scoring.__file__).resolve()
    if loaded != scoring_file.resolve():
        raise SystemExit(f"imported scorer {loaded} is not {scoring_file.resolve()}")
    return scoring


def repo_info(repo: Path) -> dict:
    commit = git(repo, "rev-parse", "HEAD")
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    status = git(repo, "status", "--porcelain")
    scorer_status = git(repo, "status", "--porcelain", "--", "data/scoring.py")
    dirty_paths = None if status is None else len([line for line in status.split("\n") if line.strip()])
    return {
        "path": rel_to_lab(repo),
        "commit": commit.strip() if commit else None,
        "branch": branch.strip() if branch else None,
        "dirty": None if dirty_paths is None else dirty_paths > 0,
        "dirty_paths": dirty_paths,
        "scorer_file": "data/scoring.py",
        "scorer_sha256": sha256_file(repo / "data" / "scoring.py"),
        "scorer_modified": None if scorer_status is None else scorer_status.strip() != "",
    }


# ── Checks that must hold before anything is written ────────────────────────


def pipeline_scores(scoring, rows: list[dict], ground_truths: list[str]) -> list[dict]:
    """Score rows with the pipeline's own batch function (data.scoring.score_experiment)."""
    scored = scoring.score_experiment([
        {
            "predicted_name": r["predicted_name"],
            "ground_truth_name": gt,
            "metadata": {"predictions": r["predictions"], "parse_ok": r["parse_ok"]},
        }
        for r, gt in zip(rows, ground_truths)
    ])
    for r, s in zip(rows, scored):
        if s.get("token_f1_topk") is None:
            raise SystemExit(f"{r['where']}: the scorer returned no top-k fields")
    return scored


def check_scorer_fidelity(scoring, stored: list[dict]) -> list[dict]:
    """Recompute every stored score from the stored names; stop on the first difference."""
    scored = pipeline_scores(scoring, stored, [r["ground_truth_name"] for r in stored])
    multi = [len(r["predictions"]) > 1 for r in stored]
    fields = {
        "token_f1": ("top-1 F1 recomputed from the stored names equals the stored token_f1", None),
        "exact_match_norm": ("top-1 exact match recomputed equals the stored exact_match_norm", None),
        "token_f1_topk": ("best-of-k F1 recomputed equals the stored token_f1_topk (rows with several candidates)", multi),
        "exact_match_topk": ("best-of-k exact match recomputed equals the stored exact_match_topk", None),
        "best_candidate_index": ("best candidate index recomputed equals the stored one", None),
        "topk_uplift": ("uplift recomputed equals the stored topk_uplift", None),
    }
    checks = []
    for field, (text, mask) in fields.items():
        chosen = [i for i in range(len(stored)) if mask is None or mask[i]]
        # Exact comparison: same code, same inputs, and JSON round-trips floats.
        bad = [i for i in chosen if scored[i][field] != stored[i][field]]
        if bad:
            i = bad[0]
            raise SystemExit(
                f"scorer fidelity: {field} differs on {len(bad)} of {len(chosen)} rows; first at {stored[i]['where']}: "
                f"stored {stored[i][field]!r}, recomputed {scored[i][field]!r}. Nothing written."
            )
        checks.append({"name": f"scorer_fidelity_{field}", "description": text, "passed": len(chosen), "of": len(chosen)})
    return checks


def check_bundle_agreement(bundle: dict, stored: list[dict]) -> list[dict]:
    """The bundle's predictions are the stored ones: same (key, model) pairs, same names."""
    by_key = bundle["predictions"]["by_key"]
    in_bundle = {(key, model) for key, models in by_key.items() for model in models}
    in_store = {(r["key"], r["model"]) for r in stored}
    if in_bundle != in_store:
        only_bundle = sorted(in_bundle - in_store)[:5]
        only_store = sorted(in_store - in_bundle)[:5]
        raise SystemExit(
            f"bundle and stored predictions differ: {len(in_bundle - in_store)} only in the bundle {only_bundle}, "
            f"{len(in_store - in_bundle)} only in the stored files {only_store}. Export the bundle again. Nothing written."
        )
    for r in stored:
        p = by_key[r["key"]][r["model"]]
        names = [c["name"] for c in r["predictions"]]
        if p["names"] != names or names[0] != r["predicted_name"] or p["experiment_id"] != r["experiment_id"]:
            raise SystemExit(
                f"{r['where']}: bundle names {p['names']!r} ({p['experiment_id']}) are not the stored candidates "
                f"{names!r} with predicted_name {r['predicted_name']!r}. Nothing written."
            )
    n = len(stored)
    return [
        {"name": "bundle_pairs_are_stored_pairs", "description": "the bundle's (key, model) pairs are the stored ones", "passed": n, "of": n},
        {"name": "bundle_names_are_stored_candidates", "description": "bundle names equal the stored candidates, and names[0] equals predicted_name", "passed": n, "of": n},
    ]


# ── Rows ────────────────────────────────────────────────────────────────────


def own_four_part_key(fn: dict) -> str | None:
    """The stable key recipe of app/routers/results.py for a function row (column slot empty)."""
    if not has_name(fn.get("dwarf_function_name")):
        return None
    return f"{fn['test_case']}|{fn['decl_file']}|{fn['decl_line']}||{fn['dwarf_function_name'].lower()}"


def rows_stored_as_published(stored: list[dict], functions: dict[str, dict]) -> tuple[list[dict], list[dict], dict, list[str]]:
    rows = []
    empty_gt, foreign_gt, foreign_key, wrong_meta_tier, tier_agrees = [], [], [], [], 0
    for r in stored:
        fn = functions.get(r["key"])
        rows.append({
            "key": r["key"],
            "test_case": r["test_case"],
            "opt": r["opt"],
            "model": r["model"],
            "experiment_id": r["experiment_id"],
            "tier": r["experiment_tier"],
            "experiment_tier": r["experiment_tier"],
            "stable_key": r["stable_key"],
            "ground_truth": r["ground_truth_name"],
            "f1_top1": r["token_f1"],
            "f1_topk": r["token_f1_topk"],
            "exact_top1": r["exact_match_norm"],
            "exact_topk": r["exact_match_topk"],
            "best_index": r["best_candidate_index"],
            "uplift": r["topk_uplift"],
        })
        if fn is None:
            continue
        if r["ground_truth_name"] == "":
            empty_gt.append(r["key"])
        elif r["ground_truth_name"] != (fn.get("dwarf_function_name") or ""):
            foreign_gt.append(r["key"])
        own = own_four_part_key(fn)
        if not r["stable_key"].startswith("_unstable") and r["stable_key"] != own:
            foreign_key.append(r["key"])
        if r["metadata_tier"] != fn["confidence_tier"]:
            wrong_meta_tier.append(r["key"])
        if r["experiment_tier"] == fn["confidence_tier"]:
            tier_agrees += 1
    n = len(stored)
    counts = {
        "stored_rows_scored_against_empty_ground_truth": len(empty_gt),
        "functions_scored_against_empty_ground_truth": len(set(empty_gt)),
        "stored_rows_scored_against_another_name": len(foreign_gt),
        "functions_scored_against_another_name": len(set(foreign_gt)),
        "stored_rows_with_stable_key_of_another_function": len(foreign_key),
        "stored_rows_with_wrong_metadata_tier": len(wrong_meta_tier),
        "stored_rows_with_experiment_tier_of_their_row": tier_agrees,
    }
    notes = [
        "Stored scores, exactly as the pipeline wrote them: nothing is corrected. `tier` is the tier of the experiment "
        "a prediction was collected in and `stable_key` is the stored metadata.stable_key (declaration column slot "
        "empty), as the thesis notebook used them; neither is the bundle row's own field.",
        f"{len(empty_gt)} predictions on {len(set(empty_gt))} functions were scored against an empty ground-truth name "
        "(review finding B1). Their F1 is 0 by construction, and their stored stable key is an `_unstable_` sentinel "
        "that the paired analysis leaves out.",
        f"{len(foreign_gt)} predictions on {len(set(foreign_gt))} functions were scored against a name that is not the "
        "name of their own function row (B2a: ground truth looked up by an id that is unique only within one program and level).",
        f"The stored stable key is not the key of the prediction's own function on {len(foreign_key)} rows, and "
        f"metadata.confidence_tier is not the row's tier on {len(wrong_meta_tier)} rows (B2c, N7). The experiment tier "
        f"is the row's tier on {tier_agrees} of {n} rows.",
    ]
    return rows, [], counts, notes


def rows_rescored(stored: list[dict], functions: dict[str, dict], scoring) -> tuple[list[dict], list[dict], dict, list[str]]:
    unscorable: list[dict] = []
    scorable: list[tuple[dict, dict]] = []
    for r in stored:
        fn = functions.get(r["key"])
        if fn is None:
            reason = REASON_NO_ROW
        elif not has_name(fn.get("dwarf_function_name")):
            reason = REASON_NO_NAME
        elif fn["confidence_tier"] not in TIERS:
            reason = REASON_NO_TIER
        else:
            scorable.append((r, fn))
            continue
        unscorable.append({"key": r["key"], "model": r["model"], "experiment_id": r["experiment_id"], "reason": reason})

    scored = pipeline_scores(scoring, [r for r, _ in scorable], [fn["dwarf_function_name"] for _, fn in scorable])
    rows = []
    gt_changed = f1_changed = tier_changed = 0
    for (r, fn), s in zip(scorable, scored):
        if fn["stable_key"] is None:  # a named row always has one
            raise SystemExit(f"bundle row {r['key']} has a name but no stable key")
        rows.append({
            "key": r["key"],
            "test_case": r["test_case"],
            "opt": r["opt"],
            "model": r["model"],
            "experiment_id": r["experiment_id"],
            "tier": fn["confidence_tier"],
            "experiment_tier": r["experiment_tier"],
            "stable_key": fn["stable_key"],
            "ground_truth": fn["dwarf_function_name"],
            "f1_top1": float(s["token_f1"]),
            "f1_topk": float(s["token_f1_topk"]),
            "exact_top1": bool(s["exact_match_norm"]),
            "exact_topk": bool(s["exact_match_topk"]),
            "best_index": int(s["best_candidate_index"]),
            "uplift": float(s["topk_uplift"]),
        })
        gt_changed += fn["dwarf_function_name"] != r["ground_truth_name"]
        f1_changed += s["token_f1"] != r["token_f1"]
        tier_changed += fn["confidence_tier"] != r["experiment_tier"]

    by_reason = {reason: sum(u["reason"] == reason for u in unscorable) for reason in (REASON_NO_ROW, REASON_NO_NAME, REASON_NO_TIER)}
    counts = {
        "unscorable_no_function_row": by_reason[REASON_NO_ROW],
        "unscorable_no_ground_truth_name": by_reason[REASON_NO_NAME],
        "unscorable_no_tier": by_reason[REASON_NO_TIER],
        "scored_with_another_ground_truth_than_stored": gt_changed,
        "scored_with_another_top1_f1_than_stored": f1_changed,
        "scored_in_another_tier_than_their_experiment": tier_changed,
    }
    notes = [
        f"Every stored prediction was scored again with the pipeline scorer (data/scoring.py, version {scoring.SCORER_VERSION}) "
        "against the ground-truth name of this dataset's function row for (test_case, opt, dwarf_function_id). `tier` and "
        "`stable_key` are that row's; `experiment_tier` is the tier the prediction was collected under.",
        f"{len(unscorable)} stored predictions are not scored: {by_reason[REASON_NO_NAME]} because their row has no "
        f"ground-truth name, {by_reason[REASON_NO_TIER]} because it has no tier, {by_reason[REASON_NO_ROW]} because "
        "this dataset has no such row. They are listed under `unscorable`.",
        f"{gt_changed} of the {len(rows)} scored predictions have another ground truth than the one they were stored "
        f"with, {f1_changed} another top-1 F1, and {tier_changed} sit in another tier than the experiment that collected them.",
    ]
    return rows, unscorable, counts, notes


def missing_predictions(bundle: dict) -> list[dict]:
    """Tiered functions for which at least one model has no stored prediction."""
    models = bundle["predictions"]["models"]
    by_key = bundle["predictions"]["by_key"]
    out = []
    for fn in bundle["functions"]:
        if fn["confidence_tier"] not in TIERS:
            continue
        have = by_key.get(fn["key"], {})
        lacking = [m for m in models if m not in have]
        if lacking:
            out.append({
                "key": fn["key"],
                "test_case": fn["test_case"],
                "opt": fn["opt"],
                "dwarf_function_name": fn.get("dwarf_function_name"),
                "tier": fn["confidence_tier"],
                "dwarf_total_range_bytes": fn["dwarf_total_range_bytes"],
                "models_missing": lacking,
                "has_no_prediction": not have,
            })
    return out


# ── Statistics (ports of the notebooks) ─────────────────────────────────────


def bootstrap_ci(data, statistic=np.mean, n_boot=N_BOOT, ci=BOOT_INTERVAL):
    """Return (lower, upper) bootstrap percentile CI for *statistic*. Notebook cell 1, verbatim."""
    data = np.asarray(data)
    data = data[~np.isnan(data)]
    if len(data) < 2:
        return (np.nan, np.nan)
    rng = np.random.default_rng(BOOT_SEED)
    boot = np.array([
        statistic(rng.choice(data, size=len(data), replace=True))
        for _ in range(n_boot)
    ])
    alpha = (1 - ci) / 2
    return (np.percentile(boot, 100 * alpha),
            np.percentile(boot, 100 * (1 - alpha)))


def rank_biserial(x, y):
    """Rank-biserial r (effect size for Wilcoxon signed-rank test). Notebook cell 1, verbatim."""
    d = np.asarray(x) - np.asarray(y)
    d = d[d != 0]
    n = len(d)
    if n == 0:
        return 0.0
    ranks = stats.rankdata(np.abs(d))
    r_plus = np.sum(ranks[d > 0])
    r_minus = np.sum(ranks[d < 0])
    return (r_plus - r_minus) / (r_plus + r_minus)


def holm(pvalues) -> np.ndarray:
    """Holm step-down adjustment; the rule of statsmodels multipletests(method="holm").

    The notebook calls statsmodels, which this environment does not have.
    Non-finite p-values are left out of the family and stay NaN.
    """
    p = np.asarray(pvalues, dtype=float)
    out = np.full(p.shape, np.nan)
    finite = np.isfinite(p)
    if finite.any():
        v = p[finite]
        order = np.argsort(v)
        adjusted = np.minimum(1.0, np.maximum.accumulate(v[order] * np.arange(len(v), 0, -1)))
        back = np.empty(len(v))
        back[order] = adjusted
        out[finite] = back
    return out


def frame(rows: list[dict]) -> pd.DataFrame:
    """The notebook's df, with its column names."""
    return pd.DataFrame({
        "model": [r["model"] for r in rows],
        "model_label": [label_of(r["model"]) for r in rows],
        "tier": [r["tier"] for r in rows],
        "experiment_tier": [r["experiment_tier"] for r in rows],
        "opt": [r["opt"] for r in rows],
        "test_case": [r["test_case"] for r in rows],
        "stable_key": [r["stable_key"] for r in rows],
        "token_f1": [r["f1_top1"] for r in rows],
        "exact_match": [r["exact_top1"] for r in rows],
        "token_f1_topk": [r["f1_topk"] for r in rows],
        "exact_match_topk": [r["exact_topk"] for r in rows],
        "topk_uplift": [r["uplift"] for r in rows],
        "best_candidate_index": [r["best_index"] for r in rows],
    })


def summary(sub: pd.DataFrame) -> dict:
    """Ranking-table columns (RESULTS cell 7, TEST_thesis_analysis cell 12) for any subset."""
    f1 = sub["token_f1"].dropna()
    ci_lo, ci_hi = bootstrap_ci(f1)
    topk = sub["token_f1_topk"].dropna()
    ci_topk_lo, ci_topk_hi = bootstrap_ci(topk)
    return {
        "n": int(len(f1)),
        "f1_mean": num(f1.mean()),
        "f1_ci_lo": num(ci_lo),
        "f1_ci_hi": num(ci_hi),
        "f1_median": num(f1.median()),
        "f1_nonzero_share": num((f1 > 0).mean()),
        "exact_rate": num(sub["exact_match"].mean()),
        "topk_f1_mean": num(topk.mean()),
        "topk_f1_ci_lo": num(ci_topk_lo),
        "topk_f1_ci_hi": num(ci_topk_hi),
        "topk_f1_median": num(topk.median()),
        "topk_exact_rate": num(sub["exact_match_topk"].mean()),
    }


def summaries(df: pd.DataFrame, labels: list[str], model_id: dict[str, str]) -> dict:
    by_model, by_model_tier, by_model_level, by_model_level_tier = [], [], [], []
    for label in labels:
        mdf = df[df["model_label"] == label]
        model = model_id[label]
        by_model.append({"model": model, **summary(mdf)})
        for tier in TIERS:
            sub = mdf[mdf["tier"] == tier]
            if len(sub) > 0:
                by_model_tier.append({"model": model, "tier": tier, **summary(sub)})
        for opt in LEVELS:
            at_level = mdf[mdf["opt"] == opt]
            if len(at_level) == 0:
                continue
            by_model_level.append({"model": model, "opt": opt, **summary(at_level)})
            for tier in TIERS:
                sub = at_level[at_level["tier"] == tier]
                if len(sub) > 0:
                    by_model_level_tier.append({"model": model, "opt": opt, "tier": tier, **summary(sub)})
    return {
        "by_model": by_model,
        "by_model_tier": by_model_tier,
        "by_model_level": by_model_level,
        "by_model_level_tier": by_model_level_tier,
    }


def paired_analysis(df: pd.DataFrame, labels: list[str], model_id: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Paired O0 -> O3 (RESULTS cells 8 and 10; counts from TEST_thesis_analysis cell 19)."""
    results: dict[str, list[dict]] = {cohort: [] for cohort in COHORTS}
    pairs: list[dict] = []
    for label in labels:
        mdf = df[df["model_label"] == label].copy()
        # Exclude NaN / sentinel / empty stable keys
        mdf = mdf[mdf["stable_key"].notna()]
        mdf = mdf[mdf["stable_key"].str.len() > 0]
        mdf = mdf[~mdf["stable_key"].str.startswith("_unstable")]

        keys_per_opt = mdf.groupby("opt")["stable_key"].apply(set)
        wides: dict[str, pd.DataFrame] = {}
        for cohort, levels in COHORTS.items():
            if not set(levels).issubset(keys_per_opt.index):
                continue
            keys = set.intersection(*[keys_per_opt[o] for o in levels])
            if not keys:
                continue
            wide = mdf[mdf["stable_key"].isin(keys)].pivot_table(
                index="stable_key", columns="opt", values="token_f1", aggfunc="mean"
            ).reindex(columns=LEVELS)
            wide["delta_O0_O3"] = wide["O0"] - wide["O3"]
            wides[cohort] = wide

            d = wide["delta_O0_O3"].dropna()
            ci_lo, ci_hi = bootstrap_ci(d)
            x, y = wide["O0"].dropna(), wide["O3"].dropna()
            common = x.index.intersection(y.index)
            x, y = x.loc[common], y.loc[common]
            try:
                _, p_w = stats.wilcoxon(x, y, alternative="greater")
            except ValueError:
                p_w = np.nan
            f1_max = wide[["O0", "O3"]].max(axis=1)
            results[cohort].append({
                "cohort": cohort,
                "model": model_id[label],
                "n_pairs": int(len(d)),
                "mean_delta": num(d.mean()),
                "ci_lo": num(ci_lo),
                "ci_hi": num(ci_hi),
                "median_delta": num(d.median()),
                "n_degraded": int((d > EPS).sum()),
                "n_improved": int((d < -EPS).sum()),
                "n_unchanged": int((d.abs() <= EPS).sum()),
                "n_always_fail": int((f1_max <= EPS).sum()),
                "p_wilcoxon": num(p_w),
                "p_holm": None,
                "rank_biserial": num(rank_biserial(x.values, y.values)),
            })

        if "o0_o3" in wides:
            all_levels = set(wides["all_levels"].index) if "all_levels" in wides else set()
            for key, row in wides["o0_o3"].iterrows():
                pairs.append({
                    "model": model_id[label],
                    "stable_key": key,
                    "f1_o0": num(row["O0"]),
                    "f1_o3": num(row["O3"]),
                    "at_all_levels": key in all_levels,
                })

    paired: list[dict] = []
    for cohort in COHORTS:
        adjusted = holm([np.nan if r["p_wilcoxon"] is None else r["p_wilcoxon"] for r in results[cohort]])
        for r, p in zip(results[cohort], adjusted):
            r["p_holm"] = num(p)
            paired.append(r)
    return paired, pairs


def uplift_analysis(df: pd.DataFrame, labels: list[str], model_id: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Top-k uplift per model and its ECDF (RESULTS cell 14)."""
    topk_df = df.dropna(subset=["token_f1_topk", "topk_uplift"]).copy()
    n_neg = int((topk_df["topk_uplift"] < -1e-9).sum())
    if n_neg:
        raise SystemExit(f"{n_neg} negative uplift values: best-of-k is below top-1 somewhere")
    rows, ecdf = [], []
    for label in labels:
        mdf = topk_df[topk_df["model_label"] == label]
        uplift = mdf["topk_uplift"]
        n = len(uplift)
        n_improved = int((uplift > 0).sum())
        mean_uplift = uplift.mean()
        ci_lo, ci_hi = bootstrap_ci(uplift)
        sd_uplift = uplift.std(ddof=1)
        cohens_d = mean_uplift / sd_uplift if sd_uplift > 0 else np.nan
        try:
            _, p_w = stats.wilcoxon(mdf["token_f1_topk"], mdf["token_f1"], alternative="greater")
        except ValueError:
            p_w = np.nan
        best = mdf["best_candidate_index"].value_counts()
        rows.append({
            "model": model_id[label],
            "n": int(n),
            "n_improved": n_improved,
            "improved_share": num(n_improved / n),
            "mean_uplift": num(mean_uplift),
            "ci_lo": num(ci_lo),
            "ci_hi": num(ci_hi),
            "cohens_d": num(cohens_d),
            "p_wilcoxon": num(p_w),
            "p_holm": None,
            "best_index_counts": [int(best.get(i, 0)) for i in range(int(mdf["best_candidate_index"].max()) + 1)],
        })
        # The notebook draws ax.step(sorted uplift, i/n, where="post"); these are
        # its distinct x values with the share of predictions at or below each.
        values, counts = np.unique(uplift.to_numpy(), return_counts=True)
        for value, cum in zip(values, np.cumsum(counts)):
            ecdf.append({"model": model_id[label], "uplift": num(value), "cum_share": num(cum / n)})
    adjusted = holm([np.nan if r["p_wilcoxon"] is None else r["p_wilcoxon"] for r in rows])
    for r, p in zip(rows, adjusted):
        r["p_holm"] = num(p)
    return rows, ecdf


def program_summary(sub: pd.DataFrame) -> dict:
    """Per-test-case scoreboard columns (TEST_case_analysis cell 18), unrounded."""
    return {
        "n": int(sub["token_f1"].count()),
        "n_stable_keys": int(sub["stable_key"].nunique()),
        "f1_mean": num(sub["token_f1"].mean()),
        "f1_median": num(sub["token_f1"].median()),
        "f1_zero_share": num((sub["token_f1"] == 0).mean()),
        "exact_rate": num(sub["exact_match"].mean()),
        "topk_f1_mean": num(sub["token_f1_topk"].mean()),
        "mean_uplift": num(sub["topk_uplift"].mean()),
    }


def compute_stats(rows: list[dict]) -> dict:
    df = frame(rows)
    labels = sorted(df["model_label"].unique())
    model_id = dict(zip(df["model_label"], df["model"]))
    out = summaries(df, labels, model_id)
    out["paired"], out["pairs"] = paired_analysis(df, labels, model_id)
    out["uplift"], out["uplift_ecdf"] = uplift_analysis(df, labels, model_id)
    out["by_program"] = [
        {"test_case": tc, **program_summary(sub)} for tc, sub in df.groupby("test_case", sort=True)
    ]
    out["by_program_model"] = [
        {"test_case": tc, "model": model_id[label], **program_summary(sub[sub["model_label"] == label])}
        for tc, sub in df.groupby("test_case", sort=True)
        for label in labels
        if (sub["model_label"] == label).any()
    ]
    relabel = df.groupby(["experiment_tier", "tier"]).size()
    out["tier_relabel"] = [
        {"experiment_tier": a, "tier": b, "n": int(relabel.get((a, b), 0))}
        for a in TIERS for b in TIERS if relabel.get((a, b), 0) > 0
    ]
    return out


# ── One dataset ─────────────────────────────────────────────────────────────


def build_scores(dataset_id: str, bundle_file: Path, kind_override: str | None, repo_override: Path | None,
                 artifact_override: Path | None, state: dict) -> dict:
    bundle = read_json(bundle_file)
    if bundle.get("dataset", {}).get("id") != dataset_id:
        raise SystemExit(f"{bundle_file} contains dataset {bundle.get('dataset', {}).get('id')!r}, not {dataset_id!r}")
    kind = kind_override or (KIND_STORED if bundle["dataset"]["kind"] == "published-artifacts" else KIND_RESCORED)

    provenance = bundle["provenance"]
    repo = repo_override or from_lab((provenance.get("pipeline_repo") or {}).get("path") or LAB.parent / "reforge")
    artifact_root = artifact_override or from_lab(provenance["artifact_root"])
    repo, artifact_root = repo.resolve(), artifact_root.resolve()

    if state.get("repo") not in (None, repo):
        raise SystemExit(f"datasets name different pipeline repos ({state['repo']} and {repo}); run them separately")
    if "scoring" not in state:
        state["repo"], state["scoring"] = repo, import_scorer(repo)
    scoring = state["scoring"]
    if state.get("artifact_root") != artifact_root:
        state["artifact_root"] = artifact_root
        state["stored"], state["stored_info"] = read_stored(artifact_root)
        state["fidelity"] = check_scorer_fidelity(scoring, state["stored"])
    stored, stored_info = state["stored"], state["stored_info"]

    checks = state["fidelity"] + check_bundle_agreement(bundle, stored)

    functions = {fn["key"]: fn for fn in bundle["functions"]}
    if kind == KIND_STORED:
        rows, unscorable, kind_counts, notes = rows_stored_as_published(stored, functions)
    else:
        rows, unscorable, kind_counts, notes = rows_rescored(stored, functions, scoring)

    if len(rows) + len(unscorable) != len(stored):
        raise SystemExit(f"{len(rows)} scored + {len(unscorable)} unscorable != {len(stored)} stored predictions")
    unknown_keys = [r["key"] for r in rows if r["key"] not in functions]
    if unknown_keys:
        raise SystemExit(f"{len(unknown_keys)} scored rows have no function row in the bundle, e.g. {unknown_keys[:3]}")

    missing = missing_predictions(bundle)
    missing_pairs = sum(len(m["models_missing"]) for m in missing)
    without_any = sum(m["has_no_prediction"] for m in missing)
    notes.append(
        f"{missing_pairs} (function, model) pairs of tiered functions have no stored prediction; {without_any} tiered "
        "functions have none from any model. They are listed under `missing_predictions`; no model was called for them."
    )
    notes.append(
        "Paired cohorts: `all_levels` is the notebook's (a stable key present at all four levels for that model); "
        "`o0_o3` (present at -O0 and -O3) is what the paper's text describes. A stable key with several rows at one "
        "level (header functions compiled into several units) enters as the mean of those rows, as in the notebook."
    )
    notes.append(
        "Holm adjustment is computed here with the rule of statsmodels multipletests(method=\"holm\"), over the models "
        "of one cohort (statsmodels is not installed). The notebook TEST_thesis_analysis adjusts over 21 tests "
        "(Wilcoxon, Friedman, slope) instead; that family is not exported."
    )
    notes.append(
        "Per-program statistics pool all models, like the notebook cell they follow; that cell was last run on three models."
    )
    info = repo_info(repo)
    if info["dirty"]:
        notes.append(
            f"The pipeline repo has {info['dirty_paths']} modified or untracked paths; data/scoring.py is "
            + ("among them." if info["scorer_modified"] else "not among them (it is the committed file).")
        )
    if stored_info["experiment_dirs_without_scores"]:
        notes.append(f"Experiment directories without scored_results.jsonl: {', '.join(stored_info['experiment_dirs_without_scores'])}.")
    unlabelled = sorted({r["model"] for r in stored} - set(MODEL_LABELS))
    if unlabelled:
        notes.append(f"Models without a notebook label, shown under their id: {', '.join(unlabelled)}.")

    model_ids = sorted({r["model"] for r in stored}, key=label_of)
    counts = {
        "stored_predictions": len(stored),
        "scored": len(rows),
        "unscorable": len(unscorable),
        "experiments": stored_info["experiments"],
        "models": len(model_ids),
        "functions_with_scores": len({r["key"] for r in rows}),
        "tiered_functions": sum(fn["confidence_tier"] in TIERS for fn in bundle["functions"]),
        "tiered_functions_without_any_prediction": without_any,
        "tiered_function_model_pairs_without_prediction": missing_pairs,
        **kind_counts,
    }

    return {
        "schema_version": SCORES_SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "kind": kind,
        "provenance": {
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "rescore_version": RESCORE_VERSION,
            "scorer_version": scoring.SCORER_VERSION,
            "pipeline_repo": info,
            "bundle": {
                "file": bundle_file.name,
                "sha256": sha256_file(bundle_file),
                "generated_at": provenance["generated_at"],
                "exporter_version": provenance["exporter_version"],
            },
            "stored_scores": {k: stored_info[k] for k in ("root", "experiments", "rows", "sha256")},
            "versions": {
                "python": platform.python_version(),
                "numpy": np.__version__,
                "scipy": scipy.__version__,
                "pandas": pd.__version__,
            },
            "method": {
                "bootstrap_resamples": N_BOOT,
                "bootstrap_seed": BOOT_SEED,
                "bootstrap_interval": BOOT_INTERVAL,
                "bootstrap": "percentile interval of the mean; numpy default_rng reseeded for every interval; "
                             "values resampled in notebook row order",
                "zero_tolerance": EPS,
                "paired_test": "Wilcoxon signed-rank, one-sided (F1 at O0 > F1 at O3), scipy defaults (zero differences dropped)",
                "uplift_test": "Wilcoxon signed-rank, one-sided (best-of-k F1 > top-1 F1), scipy defaults",
                "multiple_testing": "Holm, over the models of one cohort (paired) or over the models (uplift)",
            },
            "checks": checks,
            "counts": counts,
            "notes": notes,
        },
        "models": [{"id": m, "label": label_of(m)} for m in model_ids],
        "rows": rows,
        "unscorable": unscorable,
        "missing_predictions": missing,
        "stats": compute_stats(rows),
    }


def write_index(out_dir: Path, written: list[dict], order: list[str]) -> None:
    """scores-index.json: which datasets have a scores file. Entries of other datasets are kept."""
    file = out_dir / "scores-index.json"
    entries: dict[str, dict] = {}
    if file.exists():
        try:
            for entry in read_json(file).get("datasets", []):
                if (out_dir / entry["file"]).exists():
                    entries[entry["id"]] = entry
        except (ValueError, KeyError, TypeError, AttributeError):
            entries = {}
    for scores in written:
        entries[scores["dataset_id"]] = {
            "id": scores["dataset_id"],
            "kind": scores["kind"],
            "file": f"{scores['dataset_id']}.scores.json",
            "generated_at": scores["provenance"]["generated_at"],
            "bundle_generated_at": scores["provenance"]["bundle"]["generated_at"],
            "scorer_version": scores["provenance"]["scorer_version"],
            "rows": len(scores["rows"]),
            "unscorable": len(scores["unscorable"]),
        }
    ranked = sorted(entries.values(), key=lambda e: (order.index(e["id"]) if e["id"] in order else len(order), e["id"]))
    write_json(file, {"schema_version": SCORES_SCHEMA_VERSION, "datasets": ranked}, indent=2)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--dataset", action="append", help="dataset id; repeatable (default: every dataset in <data-dir>/index.json)")
    ap.add_argument("--data-dir", type=Path, default=LAB / "public" / "data", help="where the exported bundles are")
    ap.add_argument("--out-dir", type=Path, help="where the scores files go (default: --data-dir)")
    ap.add_argument("--repo", type=Path, help="pipeline repo root (default: the one named in the bundle)")
    ap.add_argument("--artifact-root", type=Path, help="artifact tree with results/llm (default: the one named in the bundle)")
    ap.add_argument("--kind", choices=[KIND_STORED, KIND_RESCORED], help="override the kind chosen from the bundle (for inspection)")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")

    data_dir = args.data_dir.resolve()
    out_dir = (args.out_dir or args.data_dir).resolve()
    index_file = data_dir / "index.json"
    if not index_file.exists():
        raise SystemExit(f"{index_file} does not exist. Run `npm run export` first.")
    index = read_json(index_file)
    files = {d["id"]: d["file"] for d in index["datasets"]}
    wanted = args.dataset or list(files)
    unknown = [d for d in wanted if d not in files]
    if unknown:
        raise SystemExit(f"dataset(s) {', '.join(unknown)} are not in {index_file} (known: {', '.join(files)})")

    # Build everything first: a failure in any dataset leaves all files as they were.
    state: dict = {}
    built = []
    for dataset_id in wanted:
        built.append(build_scores(dataset_id, data_dir / files[dataset_id], args.kind, args.repo, args.artifact_root, state))
        # Refuse to write into the pipeline repo or the artifact tree, whatever --out-dir says.
        for forbidden in (state["repo"], state["artifact_root"]):
            if out_dir == forbidden or forbidden in out_dir.parents:
                raise SystemExit(f"--out-dir {out_dir} lies inside {forbidden}, which this tool only reads; nothing written")

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for scores in built:
        target = out_dir / f"{scores['dataset_id']}.scores.json"
        write_json(target, scores)
        written.append(scores)
        c = scores["provenance"]["counts"]
        print(f"wrote {target} ({target.stat().st_size} bytes)")
        print(f"  kind: {scores['kind']}  scored: {c['scored']}  unscorable: {c['unscorable']}  of {c['stored_predictions']} stored predictions")
        print(f"  tiered functions without any prediction: {c['tiered_functions_without_any_prediction']}  "
              f"missing (function, model) pairs: {c['tiered_function_model_pairs_without_prediction']}")
        for row in scores["stats"]["by_model"]:
            print(f"  {label_of(row['model']):18s} n={row['n']:4d}  mean F1 {row['f1_mean']:.3f}  best-of-k {row['topk_f1_mean']:.3f}")
    write_index(out_dir, written, list(files))
    print(f"wrote {out_dir / 'scores-index.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
