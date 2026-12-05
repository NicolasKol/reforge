"""Structural complexity of each confidence tier (GOLD / SILVER / BRONZE) of a stage-5 run.

Reads the joined rows of each view (final_full, final_selection, as_written) and, when present, the stage's
tiers_tagged.jsonl.gz (origin, folded, is_funclet), and writes aggregates only: per tier, the count, the rows
dropped for having no Ghidra function, and the distribution of cyclomatic, bb_count and loc_decompiled.

    python -m bench.FuncTier_gcc.tier_complexity --target openttd
    python -m bench.FuncTier_gcc.tier_complexity <chain run folder> --target godot

See __main__.py for the options and summary.py for what is counted.
"""
from .summary import (DEFAULT_VIEWS, METRICS, TIERS, Dist, find_stage5, quantile, summarise_run,
                      summarise_view)

__all__ = ["DEFAULT_VIEWS", "METRICS", "TIERS", "Dist", "find_stage5", "quantile", "summarise_run",
           "summarise_view"]
