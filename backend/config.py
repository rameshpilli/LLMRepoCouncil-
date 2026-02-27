"""
Configuration for the RepoDebateCouncil system.
Weights, model choices, token budgets, and runtime settings.
"""

from dataclasses import dataclass, field
from typing import Optional


# --- Cost per million tokens (input / output) ---
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "claude-opus-4-6":   (5.00, 25.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-haiku-4-5":  (1.00, 5.00),
}


@dataclass
class ModelConfig:
    """Model selection per agent role."""
    analyst_model: str = "claude-sonnet-4-5"
    target_model: str = "claude-sonnet-4-5"
    moderator_model: str = "claude-opus-4-6"
    summarizer_model: str = "claude-haiku-4-5"  # For Tier 2/3 repo summarization pre-pass
    max_retries: int = 5  # App-level retries on 429 rate limits
    inter_call_delay: float = 1.0  # Seconds to wait between API calls to avoid rate limits


@dataclass
class TokenBudgets:
    """Token budget limits per agent type."""
    analyst_budget: int = 150_000     # Summaries + targeted deep-fetches (large repos can exceed 100k)
    target_budget: int = 150_000     # Full read of your repo
    moderator_budget: int = 80_000   # Synthesis with detailed implementation guidance
    summarizer_budget: int = 20_000   # Per-module summarization pass
    warn_at_percent: int = 80         # Warn when this % of budget is consumed


@dataclass
class ScoringWeights:
    """Moderator scoring rubric weights. Must sum to 1.0."""
    fit: float = 0.35          # Architectural fit (0-10)
    criticality: float = 0.30  # Gap criticality (0-10)
    effort: float = 0.20       # Effort signal, inverted (0-10)
    reference: float = 0.15    # Reference signal (0-10)

    def __post_init__(self):
        total = self.fit + self.criticality + self.effort + self.reference
        if abs(total - 1.0) > 0.01:
            raise ValueError(f"Scoring weights must sum to 1.0, got {total}")


@dataclass
class RepoProcessorConfig:
    """Settings for repo fetching and summarization."""
    large_repo_threshold: int = 50_000       # Lines; above this triggers Tier 3 mode
    lines_per_file_preview: int = 50         # First N lines per file in Tier 3
    cache_ttl_hours: int = 24                # How long cached summaries remain valid
    cache_dir: str = ".cache/repos"
    github_pat: Optional[str] = None         # GitHub PAT for private repos (or use GITHUB_PAT env var)
    summarizer_max_workers: int = 5          # Parallel workers for Tier 3 summarization
    # File patterns to always fetch (Tier 1)
    tier1_patterns: list = field(default_factory=lambda: [
        "README*", "readme*",
        "pyproject.toml", "setup.py", "setup.cfg",
        "package.json", "Cargo.toml", "go.mod",
        "docs/index.md", "docs/README.md",
        "__init__.py", "index.ts", "index.js",
    ])
    # Directories to exclude
    exclude_dirs: list = field(default_factory=lambda: [
        "tests", "test", "__tests__",
        "examples", "example",
        "__pycache__", "node_modules",
        ".git", ".github",
        "dist", "build", ".tox", ".mypy_cache",
        "vendor", "third_party",
    ])
    # File extensions to include for source analysis
    source_extensions: list = field(default_factory=lambda: [
        ".py", ".ts", ".js", ".go", ".rs", ".java", ".kt",
        ".rb", ".php", ".cs", ".scala", ".swift",
    ])


@dataclass
class DeduplicationConfig:
    """Settings for semantic deduplication."""
    similarity_threshold: float = 0.55  # Jaccard threshold (0.0 - 1.0)
    dedup_prior_runs: bool = False      # Also deduplicate against prior *_results.json


@dataclass
class DebateConfig:
    """Configuration for the debate pipeline."""
    max_proposals_per_analyst: int = 10  # Top N features each analyst proposes in Round 2
    max_rebuttals: int = 1               # Analyst can rebut once, no infinite back-and-forth
    output_dir: str = "outputs"


@dataclass
class AppConfig:
    """Top-level application configuration."""
    models: ModelConfig = field(default_factory=ModelConfig)
    tokens: TokenBudgets = field(default_factory=TokenBudgets)
    weights: ScoringWeights = field(default_factory=ScoringWeights)
    repo_processor: RepoProcessorConfig = field(default_factory=RepoProcessorConfig)
    dedup: DeduplicationConfig = field(default_factory=DeduplicationConfig)
    debate: DebateConfig = field(default_factory=DebateConfig)
    intent_hint: Optional[str] = None  # e.g., "focus on streaming and observability"
    dry_run: bool = False              # Estimate token usage without running


# Default config instance
default_config = AppConfig()
