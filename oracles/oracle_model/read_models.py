"""Read-only models of the oracle and alignment artifacts.

Split from data/schema.py; every class, function and assignment is unchanged.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class FunctionCounts(BaseModel):
    model_config = ConfigDict(extra="ignore")

    total: int = 0
    accept: int = 0
    warn: int = 0
    reject: int = 0

    @model_validator(mode="after")
    def _check_total(self) -> "FunctionCounts":
        expected = self.accept + self.warn + self.reject
        if self.total != expected:
            raise ValueError(
                f"FunctionCounts.total={self.total} != "
                f"accept({self.accept})+warn({self.warn})"
                f"+reject({self.reject})={expected}"
            )
        return self


class OracleReport(BaseModel):
    """Top-level oracle report produced by ``oracle_dwarf``."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = ""
    verdict: str = ""
    function_counts: FunctionCounts = FunctionCounts()


class PairCounts(BaseModel):
    model_config = ConfigDict(extra="ignore")

    match: int = 0
    ambiguous: int = 0
    no_match: int = 0
    non_target: int = 0


class AlignmentReport(BaseModel):
    """Top-level alignment report produced by ``join_dwarf_ts``."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = ""
    pair_counts: PairCounts = PairCounts()
    reason_counts: Dict[str, int] = {}
    thresholds: Dict[str, Any] = {}


class CandidateScore(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ts_func_id: str = ""
    tu_path: str = ""
    function_name: Optional[str] = None
    context_hash: str = ""
    overlap_count: int = 0
    overlap_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    gap_count: int = 0


class AlignmentPair(BaseModel):
    model_config = ConfigDict(extra="ignore")

    dwarf_function_id: str
    dwarf_function_name: Optional[str] = None
    dwarf_verdict: str = ""
    best_ts_func_id: Optional[str] = None
    best_tu_path: Optional[str] = None
    best_ts_function_name: Optional[str] = None
    overlap_count: int = 0
    total_count: int = 0
    overlap_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    gap_count: int = 0
    verdict: str = ""
    reasons: List[str] = []
    candidates: List[CandidateScore] = []

    # Source declaration identity (oracle_dwarf v0.3 / joiner v0.2)
    decl_file: Optional[str] = None
    decl_line: Optional[int] = None
    decl_column: Optional[int] = None
    comp_dir: Optional[str] = None


class NonTargetEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    dwarf_function_id: str
    name: Optional[str] = None
    dwarf_verdict: str = "REJECT"
    dwarf_reasons: List[str] = []

    # Source declaration identity (oracle_dwarf v0.3 / joiner v0.2)
    decl_file: Optional[str] = None
    decl_line: Optional[int] = None
    decl_column: Optional[int] = None
    comp_dir: Optional[str] = None


class AlignmentPairsOutput(BaseModel):
    """Wrapper for the full ``alignment_pairs.json`` document."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = ""
    pairs: List[AlignmentPair] = []
    non_targets: List[NonTargetEntry] = []
