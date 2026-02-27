"""
Pydantic models for feature manifests produced in Round 1.
"""

from pydantic import BaseModel, Field
from typing import Optional
from enum import Enum


class MaturityLevel(str, Enum):
    EXPERIMENTAL = "experimental"
    BETA = "beta"
    STABLE = "stable"
    MATURE = "mature"


class Feature(BaseModel):
    """A single feature extracted from a repository."""
    id: str = Field(..., description="Unique feature ID, e.g. feat_001")
    name: str = Field(..., description="Short descriptive name")
    category: str = Field(
        ...,
        description=(
            "Category: memory, tool-use, streaming, observability, "
            "multi-agent coordination, error handling / retries, persistence, "
            "human-in-the-loop, evaluation / testing, security, deployment, "
            "extensibility / plugins, or custom"
        ),
    )
    description: str = Field(..., description="What this feature does, 1-3 sentences")
    evidence: list[str] = Field(
        default_factory=list,
        description="File paths or doc references that prove this feature exists",
    )
    maturity: MaturityLevel = Field(
        default=MaturityLevel.STABLE,
        description="How mature/stable is this feature",
    )


class FeatureManifest(BaseModel):
    """Structured feature manifest for one repository (Round 1 output)."""
    repo: str = Field(..., description="Repository name or identifier")
    features: list[Feature] = Field(default_factory=list)


class FeatureMapEntry(BaseModel):
    """Single entry from the user's feature_map.json backlog."""
    id: str
    name: str
    status: Optional[str] = None  # planned, in_progress, done
    tags: list[str] = Field(default_factory=list)


class FeatureMap(BaseModel):
    """The user's existing feature backlog for deduplication."""
    features: list[FeatureMapEntry] = Field(default_factory=list)
