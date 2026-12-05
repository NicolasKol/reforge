"""Loader for the truth-to-decompiler join and the Ghidra outputs of a synthetic tree.

Split from data/loader.py; every class, function and assignment is unchanged.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
from bench.results import layout_v1 as paths
from bench.datasets.oracle_dataset import DEFAULT_ARTIFACTS_ROOT, _load_json, log


@dataclass
class GhidraJoinDataset:
    """Container for the Ghidra-join DataFrames.

    Attributes
    ----------
    functions : pd.DataFrame
        One row per DWARF function from ``joined_functions.jsonl``.
        All fields from :class:`JoinedFunctionRow` are preserved as columns.

    reports : pd.DataFrame
        One row per ``(test_case, opt)`` with flattened yield counts,
        confidence funnel, exclusion summary, high-confidence slice,
        and decompiler distribution percentiles.

    test_cases : list[str]
        Ordered list of test-case names included.

    opt_levels : list[str]
        Optimization levels loaded.
    """

    functions: pd.DataFrame
    reports: pd.DataFrame
    test_cases: List[str] = field(default_factory=list)
    opt_levels: List[str] = field(default_factory=list)


def _flatten_join_report(
    test_case: str, opt: str, raw: Dict[str, Any],
) -> Dict[str, Any]:
    """Flatten a join_report.json into a single dict for df_reports."""
    row: Dict[str, Any] = {"test_case": test_case, "opt": opt}

    # Yield counts
    yc = raw.get("yield_counts", {})
    for k, v in yc.items():
        row[k] = v

    # High confidence
    hc = raw.get("high_confidence", {})
    row["hc_total"] = hc.get("total", 0)
    row["hc_count"] = hc.get("high_confidence_count", 0)
    row["hc_yield_rate"] = hc.get("yield_rate", 0.0)

    # Exclusion summary
    es = raw.get("exclusion_summary", {})
    for k in ("n_total_dwarf", "n_no_range", "n_non_target",
              "n_noise_aux", "n_oracle_reject",
              "n_eligible_for_join", "n_eligible_for_gold"):
        row[f"excl_{k}"] = es.get(k, 0)

    # Confidence funnel
    cf = raw.get("confidence_funnel", {})
    for k, v in cf.items():
        row[f"funnel_{k}"] = v

    # Decompiler distributions
    dec = raw.get("decompiler", {})
    # CFG completeness fractions
    for level, frac in dec.get("cfg_completeness_fractions", {}).items():
        row[f"cfg_frac_{level}"] = frac
    # Warning prevalence
    for warn, cnt in dec.get("warning_prevalence", {}).items():
        row[f"dec_warn_{warn}"] = cnt
    # Percentile distributions
    for metric in ("cyclomatic", "insn_to_c_ratio", "asm_insn_count",
                   "placeholder_type_rate", "goto_density"):
        for pct, val in dec.get(f"{metric}_percentiles", {}).items():
            row[f"dec_{metric}_{pct}"] = val
    row["dec_n_fat_functions"] = dec.get("n_fat_functions", 0)
    row["dec_n_indirect_jumps"] = dec.get("n_has_indirect_jumps", 0)

    # Join warnings
    for warn, cnt in raw.get("join_warning_histogram", {}).items():
        row[f"jw_{warn}"] = cnt

    # QW audit
    qa = raw.get("quality_weight_audit", {})
    row["qa_n_qw_gt_1"] = qa.get("n_quality_weight_gt_1", 0)
    row["qa_n_qw_lt_0"] = qa.get("n_quality_weight_lt_0", 0)

    # Collision summary
    cs = raw.get("collision_summary", {})
    row["collision_max_dwarf_per_ghidra"] = cs.get("max_dwarf_per_ghidra", 0)
    row["collision_n_multi_dwarf"] = cs.get(
        "n_ghidra_funcs_with_multi_dwarf", 0,
    )

    # Invariant violations
    row["n_invariant_violations"] = len(raw.get("invariant_violations", []))

    return row


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    """Read a JSONL file, returning a list of parsed dicts."""
    rows: List[Dict[str, Any]] = []
    if not path.exists():
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_ghidra_dataset(
    artifacts_root: Optional[Path] = None,
    *,
    test_cases: Optional[List[str]] = None,
    opt_levels: Optional[List[str]] = None,
    variant: str = "stripped",
) -> GhidraJoinDataset:
    """Load Ghidra-join artifacts into a :class:`GhidraJoinDataset`.

    Parameters
    ----------
    artifacts_root
        Path to the ``artifacts/synthetic`` directory.
        Defaults to ``<reforge>/docker/local-files/artifacts/synthetic``.
    test_cases
        Explicit list of test-case directory names to include.
        ``None`` discovers all directories.
    opt_levels
        Optimization levels to load.  Defaults to all four.
    variant
        Build variant.  Defaults to ``"stripped"``.
    """
    if artifacts_root is None:
        artifacts_root = DEFAULT_ARTIFACTS_ROOT
    artifacts_root = Path(artifacts_root).resolve()

    if opt_levels is None:
        opt_levels = ["O0", "O1", "O2", "O3"]

    all_tests = paths.discover_test_cases(artifacts_root)
    if test_cases is not None:
        selected = [t for t in all_tests if t in test_cases]
        if not selected:
            raise ValueError(
                f"None of {test_cases} found in {all_tests}"
            )
    else:
        selected = all_tests

    log.info(
        "loading ghidra-join: %d test case(s), opts=%s, variant=%s",
        len(selected), opt_levels, variant,
    )

    rows_functions: List[Dict[str, Any]] = []
    rows_reports: List[Dict[str, Any]] = []

    for tc in selected:
        for opt in opt_levels:
            # Functions (JSONL)
            func_path = paths.joined_functions_path(
                artifacts_root, tc, opt, variant,
            )
            rows_functions.extend(_load_jsonl(func_path))

            # Report (JSON)
            report_raw = _load_json(
                paths.join_report_path(artifacts_root, tc, opt, variant)
            )
            if report_raw is not None:
                rows_reports.append(
                    _flatten_join_report(tc, opt, report_raw)
                )
            else:
                log.warning(
                    "missing join report for %s/%s — skipping", tc, opt,
                )

    df_functions = pd.DataFrame(rows_functions)
    df_reports = pd.DataFrame(rows_reports).fillna(0)

    # Coerce integer columns in reports
    int_cols = [
        c for c in df_reports.columns
        if c.startswith(("excl_", "funnel_", "jw_", "qa_", "collision_"))
        or c in ("hc_total", "hc_count", "n_invariant_violations",
                 "n_dwarf_funcs", "n_joined_to_ghidra", "n_joined_strong",
                 "n_joined_weak", "n_no_range", "n_multi_match", "n_no_match")
    ]
    int_cols = [c for c in int_cols if c in df_reports.columns]
    if int_cols:
        df_reports[int_cols] = df_reports[int_cols].astype(int)

    log.info(
        "loaded %d joined functions, %d report rows",
        len(df_functions), len(df_reports),
    )

    return GhidraJoinDataset(
        functions=df_functions,
        reports=df_reports,
        test_cases=selected,
        opt_levels=opt_levels,
    )


def load_functions_with_decompiled(
    test_case: str,
    opt: str,
    variant: str = "stripped",
    *,
    tier: Optional[str] = None,
    artifacts_root: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Load joined function rows enriched with Ghidra decompiled C.

    Reads ``joined_functions.jsonl`` for identity / ground truth and
    ``ghidra_decompile/functions.jsonl`` for the ``c_raw`` field, joining
    on ``ghidra_func_id`` ↔ ``function_id``.

    Parameters
    ----------
    test_case
        Test-case directory name (e.g. ``"t02"``).
    opt
        Optimization level (e.g. ``"O0"``).
    variant
        Build variant.  Defaults to ``"stripped"``.
    tier
        If given, filter to rows matching this ``confidence_tier``
        (e.g. ``"GOLD"``).
    artifacts_root
        Override the default artifact root path.

    Returns
    -------
    list[dict]
        Each dict contains all fields from ``joined_functions.jsonl``
        plus ``c_raw`` from the Ghidra decompilation.
    """
    if artifacts_root is None:
        artifacts_root = DEFAULT_ARTIFACTS_ROOT
    artifacts_root = Path(artifacts_root).resolve()

    # 1) Load joined functions (identity + ground truth)
    joined_path = paths.joined_functions_path(
        artifacts_root, test_case, opt, variant,
    )
    joined_rows = _load_jsonl(joined_path)

    if not joined_rows:
        return []

    # 2) Load ghidra decompiled functions (for c_raw)
    ghidra_path = paths.ghidra_functions_path(
        artifacts_root, test_case, opt, variant,
    )
    ghidra_rows = _load_jsonl(ghidra_path)

    # Build lookup: function_id → c_raw (+ decompile_status)
    ghidra_lookup: Dict[str, Dict[str, Any]] = {}
    for gr in ghidra_rows:
        fid = gr.get("function_id", "")
        if fid:
            ghidra_lookup[fid] = {
                "c_raw": gr.get("c_raw"),
                "decompile_status": gr.get("decompile_status"),
                "loc_decompiled": gr.get("c_line_count"),
                "cyclomatic": gr.get("cyclomatic"),
                "bb_count": gr.get("bb_count"),
            }

    # 3) Merge
    results: List[Dict[str, Any]] = []
    for row in joined_rows:
        # Optional tier filter
        if tier and row.get("confidence_tier", "") != tier:
            continue

        gfid = row.get("ghidra_func_id", "")
        ghidra_info = ghidra_lookup.get(gfid, {})

        merged = {
            "test_case": test_case,
            "opt": opt,
            "variant": variant,
            "dwarf_function_id": row.get("dwarf_function_id", ""),
            "dwarf_function_name": row.get("dwarf_function_name"),
            "dwarf_function_name_norm": row.get("dwarf_function_name_norm"),
            "ghidra_func_id": gfid,
            "ghidra_entry_va": row.get("ghidra_entry_va"),
            "ghidra_name": row.get("ghidra_name"),
            "ghidra_match_kind": row.get("ghidra_match_kind"),
            "c_raw": ghidra_info.get("c_raw"),
            "decompile_status": ghidra_info.get("decompile_status")
                                or row.get("decompile_status"),
            "decl_file": row.get("decl_file"),
            "decl_line": row.get("decl_line"),
            "decl_column": row.get("decl_column"),
            "confidence_tier": row.get("confidence_tier", ""),
            "quality_weight": row.get("quality_weight"),
            "overlap_ratio": row.get("align_overlap_ratio"),
            "pc_overlap_ratio": row.get("pc_overlap_ratio"),
            "is_high_confidence": row.get("is_high_confidence"),
            "eligible_for_gold": row.get("eligible_for_gold"),
            # functions.jsonl carries c_line_count only; the CFG metrics live
            # in cfg.jsonl and are already merged into the joined row.
            "loc_decompiled": ghidra_info.get("loc_decompiled")
                              if ghidra_info.get("loc_decompiled") is not None
                              else row.get("loc_decompiled"),
            "cyclomatic": row.get("cyclomatic"),
            "bb_count": row.get("bb_count"),
        }
        results.append(merged)

    log.info(
        "load_functions_with_decompiled: %s/%s/%s → %d rows (tier=%s)",
        test_case, opt, variant, len(results), tier,
    )
    return results


def load_ghidra_calls(
    test_case: str,
    opt: str,
    variant: str = "stripped",
    *,
    artifacts_root: Optional[Path] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Load Ghidra call-graph edges, grouped by caller function ID.

    Returns
    -------
    dict[str, list[dict]]
        ``function_id → [{callee_name, call_kind, is_external_target}, …]``
    """
    if artifacts_root is None:
        artifacts_root = DEFAULT_ARTIFACTS_ROOT
    artifacts_root = Path(artifacts_root).resolve()

    call_path = paths.ghidra_calls_path(artifacts_root, test_case, opt, variant)
    rows = _load_jsonl(call_path)

    lookup: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        fid = r.get("caller_function_id", "")
        if not fid:
            continue
        lookup.setdefault(fid, []).append({
            "callee_name": r.get("callee_name"),
            "call_kind": r.get("call_kind", "UNKNOWN"),
            "is_external_target": r.get("is_external_target", False),
        })
    return lookup


def load_ghidra_cfg(
    test_case: str,
    opt: str,
    variant: str = "stripped",
    *,
    artifacts_root: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """Load Ghidra CFG summaries, keyed by function ID.

    Returns
    -------
    dict[str, dict]
        ``function_id → {bb_count, edge_count, cyclomatic,
        has_indirect_jumps, cfg_completeness}``
    """
    if artifacts_root is None:
        artifacts_root = DEFAULT_ARTIFACTS_ROOT
    artifacts_root = Path(artifacts_root).resolve()

    cfg_path = paths.ghidra_cfg_path(artifacts_root, test_case, opt, variant)
    rows = _load_jsonl(cfg_path)

    lookup: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        fid = r.get("function_id", "")
        if not fid:
            continue
        lookup[fid] = {
            "bb_count": r.get("bb_count", 0),
            "edge_count": r.get("edge_count", 0),
            "cyclomatic": r.get("cyclomatic", 0),
            "has_indirect_jumps": r.get("has_indirect_jumps", False),
            "cfg_completeness": r.get("cfg_completeness", "UNKNOWN"),
        }
    return lookup


def load_ghidra_variables(
    test_case: str,
    opt: str,
    variant: str = "stripped",
    *,
    artifacts_root: Optional[Path] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Load Ghidra variable declarations, grouped by owning function ID.

    Returns
    -------
    dict[str, list[dict]]
        ``function_id → [{name, type_str, var_kind, storage_class}, …]``
    """
    if artifacts_root is None:
        artifacts_root = DEFAULT_ARTIFACTS_ROOT
    artifacts_root = Path(artifacts_root).resolve()

    var_path = paths.ghidra_variables_path(artifacts_root, test_case, opt, variant)
    rows = _load_jsonl(var_path)

    lookup: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        fid = r.get("function_id", "")
        if not fid:
            continue
        lookup.setdefault(fid, []).append({
            "name": r.get("name", ""),
            "type_str": r.get("type_str", ""),
            "var_kind": r.get("var_kind", ""),
            "storage_class": r.get("storage_class", ""),
        })
    return lookup
