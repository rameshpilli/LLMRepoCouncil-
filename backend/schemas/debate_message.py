"""
Pydantic models for Round 2 debate messages and Round 3 final output.
"""

from pydantic import BaseModel, Field
from typing import Optional
from enum import Enum
from datetime import datetime, timezone

from backend.schemas.feature_manifest import FeatureManifest


# --- Round 2: Debate ---

class CompatibilityVerdict(str, Enum):
    COMPATIBLE = "COMPATIBLE"
    INCOMPATIBLE = "INCOMPATIBLE"
    ALREADY_PRESENT = "ALREADY_PRESENT"


class DebateProposal(BaseModel):
    """A single feature proposal from an Analyst Agent."""
    feature_id: str
    argument: str = Field(..., description="Why this feature is relevant to the target")
    benefit: str = Field(default="", description="Concrete benefit to the target repo if this feature is added")
    expected_impact: str = Field(default="", description="What changes when this feature is implemented — measurable outcomes")
    implementation_hint: str = Field(default="", description="High-level approach: key files/modules to change, patterns to follow")
    priority_signal: str = Field(default="medium", description="low, medium, or high")


class DebateMessage(BaseModel):
    """Structured debate message from an Analyst Agent (Round 2)."""
    from_agent: str = Field(..., alias="from", description="e.g. analyst_langchain")
    round: int = 2
    proposals: list[DebateProposal] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class TargetResponse(BaseModel):
    """Target Repo Agent's response to a single proposal."""
    feature_id: str
    verdict: CompatibilityVerdict
    reason: Optional[str] = None  # Required for INCOMPATIBLE, optional otherwise


class TargetDebateMessage(BaseModel):
    """Target Repo Agent's full response in Round 2."""
    from_agent: str = Field(default="target_repo_agent", alias="from")
    round: int = 2
    responses: list[TargetResponse] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class ArchitecturalSummary(BaseModel):
    """Target repo's architectural overview shared at start of Round 2."""
    tech_stack: list[str] = Field(default_factory=list, description="e.g. ['Python 3.11', 'asyncio', 'FastAPI']")
    key_patterns: list[str] = Field(default_factory=list, description="e.g. ['plugin architecture', 'event-driven']")
    constraints: list[str] = Field(default_factory=list, description="e.g. ['Python-only', 'no Rust FFI']")
    summary: str = Field(default="", description="Free-text architectural overview")


# --- Round 3: Final Output ---

class ScoreBreakdown(BaseModel):
    fit: float = Field(..., ge=0, le=10)
    criticality: float = Field(..., ge=0, le=10)
    effort: float = Field(..., ge=0, le=10)
    reference: float = Field(..., ge=0, le=10)


class RankedFeature(BaseModel):
    """A feature in the final ranked output."""
    rank: int
    name: str
    category: str
    description: str = Field(default="", description="What this feature does and why it matters")
    score: float
    score_breakdown: ScoreBreakdown
    present_in_references: list[str] = Field(default_factory=list)
    moderator_rationale: str
    benefit: str = Field(default="", description="Concrete benefit to the target repo")
    expected_outcome: str = Field(default="", description="What happens after this feature is implemented")
    implementation_steps: list[str] = Field(default_factory=list, description="Ordered steps to implement this feature")
    files_affected: list[str] = Field(default_factory=list, description="Key files/modules that need changes")
    suggested_ticket_title: str
    effort_estimate: str = Field(default="medium", description="low, medium, or high")
    reference_repos: list[str] = Field(default_factory=list, description="Which reference repos have this feature")
    status: str = Field(default="new")


class DroppedFeature(BaseModel):
    """A feature that was dropped during synthesis."""
    name: str
    reason: str
    dropped_by: str  # "target_repo_agent" or "moderator"


class TargetRound1Output(BaseModel):
    """Combined output for Target Agent Round 1 (manifest + architecture)."""
    manifest: FeatureManifest
    architecture: ArchitecturalSummary


class DebateResult(BaseModel):
    """Final output schema (Section 5 of spec)."""
    run_id: str
    target_repo: str
    reference_repos: list[str] = Field(default_factory=list)
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    features: list[RankedFeature] = Field(default_factory=list)
    dropped_features: list[DroppedFeature] = Field(default_factory=list)
    metadata: Optional[dict] = None  # Token usage, timing, etc.
