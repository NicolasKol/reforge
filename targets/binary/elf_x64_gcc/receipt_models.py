"""Read-only models of the builder's build receipt.

Split from data/schema.py; every class, function and assignment is unchanged.
"""

from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, ConfigDict


class ElfMeta(BaseModel):
    model_config = ConfigDict(extra="ignore")

    elf_type: str = ""
    arch: str = ""
    build_id: Optional[str] = None


class DebugPresence(BaseModel):
    model_config = ConfigDict(extra="ignore")

    has_debug_sections: bool = False


class ArtifactMeta(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path_rel: str = ""
    sha256: str = ""
    size_bytes: Optional[int] = None
    elf: ElfMeta = ElfMeta()
    debug_presence: Optional[DebugPresence] = None


class BuildCell(BaseModel):
    model_config = ConfigDict(extra="ignore")

    optimization: str = ""
    variant: str = ""
    status: str = ""
    artifact: Optional[ArtifactMeta] = None


class BuildReceipt(BaseModel):
    """Top-level build receipt produced by the builder worker."""

    model_config = ConfigDict(extra="ignore")

    builds: List[BuildCell] = []
