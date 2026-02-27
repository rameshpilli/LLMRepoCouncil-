"""
Moderator Agent (Section 3.3 of spec).

Does not just tally votes. It must:
  1. Understand the target repo's architecture before scoring
  2. Score features on: fit, criticality, effort, reference signal
  3. Deduplicate against feature_map.json and optionally prior runs
  4. Produce the final ranked output

Uses Anthropic structured outputs (output_config.format) to enforce
valid JSON responses matching our Pydantic schemas.
"""

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import anthropic

from backend.llm_gateway import get_gateway

from backend.config import AppConfig, default_config
from backend.token_tracker import get_tracker
from backend.repo_processor.deduplicator import SemanticDeduplicator
from backend.schemas.feature_manifest import FeatureManifest
from backend.schemas.debate_message import (
    ArchitecturalSummary,
    DebateMessage,
    TargetDebateMessage,
    TargetResponse,
    CompatibilityVerdict,
    DebateResult,
    RankedFeature,
    DroppedFeature,
    ScoreBreakdown,
)
from backend.schemas.json_schemas import make_array_output_config

logger = logging.getLogger(__name__)

SYNTHESIS_SYSTEM_PROMPT = """You are the Moderator Agent for a multi-agent debate about software features.

Your job is to score, rank, and produce ACTIONABLE implementation guidance for each proposed feature.

SCORING RUBRIC (0-10 per dimension):
- fit: Architectural fit — Can this be added without restructuring? Informed by the Target Repo Agent's compatibility verdict.
- criticality: Gap criticality — How much does the absence hurt competitiveness?
- effort: Effort signal (INVERTED) — Lower effort → higher score. Infer from reference implementation complexity.
- reference: Reference signal — Is this well-adopted across multiple reference repos?

For each feature, you MUST provide ALL of the following fields:
{
  "rank": 1,
  "name": "Feature name",
  "category": "category",
  "description": "Clear 2-3 sentence description of what this feature does and why it matters",
  "score": 8.7,
  "score_breakdown": {"fit": 9, "criticality": 9, "effort": 7, "reference": 8},
  "present_in_references": ["repo1", "repo2"],
  "moderator_rationale": "2-3 sentence explanation of WHY this score, referencing debate evidence",
  "benefit": "Concrete benefit (e.g., 'Enables automatic recovery from transient failures, reducing manual intervention by ~80%')",
  "expected_outcome": "What happens after implementation (e.g., 'API uptime improves as transient failures auto-recover. On-call pages for timeout errors drop significantly.')",
  "implementation_steps": [
    "Step 1: Create retry middleware following the decorator pattern from the reference repo",
    "Step 2: Add configuration options (max_retries, backoff_factor)",
    "Step 3: Apply to all external API calls",
    "Step 4: Write unit tests with mocked failures"
  ],
  "files_affected": ["backend/middleware/retry.py", "backend/config.py"],
  "suggested_ticket_title": "Actionable ticket title",
  "effort_estimate": "low | medium | high",
  "reference_repos": ["repo1", "repo2"],
  "status": "new"
}

CRITICAL REQUIREMENTS:
- implementation_steps MUST be specific and actionable — mention patterns and approaches from the reference repos
- benefit and expected_outcome MUST be concrete, not vague platitudes
- files_affected should list key files/modules that need to be created or modified in the target repo
- reference_repos should list which reference repos already have this feature
- description should explain WHAT the feature is and WHY it matters

Be rigorous. Don't inflate scores. A score of 5 is average, not bad.
Features marked INCOMPATIBLE by the Target Repo Agent should get fit=0-2 and be flagged as "future/stretch".
Features marked ALREADY_PRESENT should be dropped entirely.

Output as JSON array of scored features, sorted by score descending."""


def _extract_text(response) -> str:
    for block in response.content:
        if block.type == "text":
            return block.text
    return ""


def _extract_json(text: str) -> str:
    if "```json" in text:
        return text.split("```json")[1].split("```")[0].strip()
    if "```" in text:
        return text.split("```")[1].split("```")[0].strip()
    return text.strip()


class ModeratorAgent:
    """Moderator Agent: synthesizes debate into a final ranked list."""

    def __init__(
        self,
        config: AppConfig | None = None,
        feature_map_path: str | None = None,
    ):
        self.config = config or default_config
        self.gateway = get_gateway()
        self.agent_id = "moderator"
        self.deduplicator = SemanticDeduplicator(
            feature_map_path=feature_map_path,
            similarity_threshold=self.config.dedup.similarity_threshold,
        )

        # Load prior run results for dedup if configured
        if self.config.dedup.dedup_prior_runs:
            self._load_prior_runs()

        get_tracker().register_agent(
            self.agent_id,
            model=self.config.models.moderator_model,
            budget=self.config.tokens.moderator_budget,
        )

    def _load_prior_runs(self):
        """Load feature names from prior result files for dedup."""
        output_dir = Path(self.config.debate.output_dir)
        if not output_dir.exists():
            return
        for result_file in output_dir.glob("*_results.json"):
            try:
                data = json.loads(result_file.read_text())
                for feat in data.get("features", []):
                    name = feat.get("name", "")
                    if name:
                        self.deduplicator.add_backlog_entry(
                            entry_id=f"prior_{result_file.stem}",
                            name=name,
                            tags=[feat.get("category", "")],
                        )
                logger.info(f"Loaded prior run for dedup: {result_file.name}")
            except Exception as e:
                logger.debug(f"Skipping prior result {result_file}: {e}")

    def _call_api(self, **kwargs):
        """Call the Anthropic API via the centralized gateway with token tracking."""
        response = self.gateway.call(**kwargs)
        get_tracker().record_usage(self.agent_id, response)
        return response

    def synthesize(
        self,
        run_id: str,
        target_repo: str,
        reference_repos: list[str],
        target_architecture: ArchitecturalSummary,
        target_manifest: FeatureManifest,
        analyst_manifests: list[FeatureManifest],
        analyst_proposals: list[DebateMessage],
        target_evaluation: TargetDebateMessage,
        analyst_rebuttals: list[DebateMessage | None],
    ) -> DebateResult:
        """Round 3: Full synthesis."""
        logger.info(f"[{self.agent_id}] Starting Round 3 synthesis")

        debate_context = self._build_debate_context(
            target_architecture=target_architecture,
            target_manifest=target_manifest,
            analyst_manifests=analyst_manifests,
            analyst_proposals=analyst_proposals,
            target_evaluation=target_evaluation,
            analyst_rebuttals=analyst_rebuttals,
            reference_repos=reference_repos,
        )

        scored_features = self._llm_score_features(debate_context)

        # Apply weighted scoring
        for feature in scored_features:
            feature.score = self._compute_weighted_score(feature.score_breakdown)

        scored_features.sort(key=lambda f: f.score, reverse=True)
        for i, f in enumerate(scored_features):
            f.rank = i + 1

        # Deduplication pass
        final_features = []
        dropped_features = []

        # Collect ALREADY_PRESENT drops from target agent
        for resp in target_evaluation.responses:
            if resp.verdict == CompatibilityVerdict.ALREADY_PRESENT:
                feat_name = self._find_feature_name(resp.feature_id, analyst_proposals)
                dropped_features.append(DroppedFeature(
                    name=feat_name,
                    reason=f"already present — {resp.reason or 'identified by target agent'}",
                    dropped_by="target_repo_agent",
                ))

        for feature in scored_features:
            dedup_result = self.deduplicator.check_duplicate(feature.name, feature.category)
            if dedup_result.is_duplicate:
                dropped_features.append(DroppedFeature(
                    name=feature.name,
                    reason=f"already in feature_map.json ({dedup_result.matched_backlog_id})",
                    dropped_by="moderator",
                ))
                continue
            final_features.append(feature)

        for i, f in enumerate(final_features):
            f.rank = i + 1

        result = DebateResult(
            run_id=run_id,
            target_repo=target_repo,
            reference_repos=reference_repos,
            generated_at=datetime.now(timezone.utc).isoformat(),
            features=final_features,
            dropped_features=dropped_features,
        )

        logger.info(
            f"[{self.agent_id}] Synthesis complete: "
            f"{len(final_features)} features ranked, {len(dropped_features)} dropped"
        )
        return result

    def _compute_weighted_score(self, breakdown: ScoreBreakdown) -> float:
        w = self.config.weights
        score = (
            breakdown.fit * w.fit
            + breakdown.criticality * w.criticality
            + breakdown.effort * w.effort
            + breakdown.reference * w.reference
        )
        return round(score, 1)

    def _build_debate_context(
        self,
        target_architecture: ArchitecturalSummary,
        target_manifest: FeatureManifest,
        analyst_manifests: list[FeatureManifest],
        analyst_proposals: list[DebateMessage],
        target_evaluation: TargetDebateMessage,
        analyst_rebuttals: list[DebateMessage | None],
        reference_repos: list[str],
    ) -> str:
        parts = []

        parts.append("=== TARGET REPO ARCHITECTURE ===")
        parts.append(f"Tech stack: {', '.join(target_architecture.tech_stack)}")
        parts.append(f"Key patterns: {', '.join(target_architecture.key_patterns)}")
        parts.append(f"Constraints: {', '.join(target_architecture.constraints)}")
        parts.append(f"Summary: {target_architecture.summary}")

        parts.append("\n=== TARGET EXISTING FEATURES ===")
        for f in target_manifest.features:
            parts.append(f"- {f.name} ({f.category}): {f.description}")

        parts.append("\n=== REFERENCE REPO FEATURES ===")
        for manifest in analyst_manifests:
            parts.append(f"\n[{manifest.repo}]")
            for f in manifest.features:
                parts.append(f"  - {f.id}: {f.name} ({f.category}) — {f.description}")

        parts.append("\n=== ANALYST PROPOSALS (Round 2) ===")
        for msg in analyst_proposals:
            parts.append(f"\nFrom {msg.from_agent}:")
            for p in msg.proposals:
                parts.append(f"  - {p.feature_id}: {p.argument} [priority: {p.priority_signal}]")
                if p.benefit:
                    parts.append(f"    Benefit: {p.benefit}")
                if p.expected_impact:
                    parts.append(f"    Expected impact: {p.expected_impact}")
                if p.implementation_hint:
                    parts.append(f"    Implementation hint: {p.implementation_hint}")

        parts.append("\n=== TARGET AGENT VERDICTS ===")
        for r in target_evaluation.responses:
            parts.append(f"  - {r.feature_id}: {r.verdict.value} — {r.reason or 'no reason given'}")

        rebuttals_present = [r for r in analyst_rebuttals if r is not None]
        if rebuttals_present:
            parts.append("\n=== ANALYST REBUTTALS ===")
            for msg in rebuttals_present:
                parts.append(f"\nFrom {msg.from_agent}:")
                for p in msg.proposals:
                    parts.append(f"  - {p.feature_id}: {p.argument}")

        parts.append(f"\n=== REFERENCE REPOS: {', '.join(reference_repos)} ===")

        w = self.config.weights
        parts.append(
            f"\n=== SCORING WEIGHTS ===\n"
            f"fit: {w.fit}, criticality: {w.criticality}, effort: {w.effort}, reference: {w.reference}"
        )

        return "\n".join(parts)

    def _llm_score_features(self, debate_context: str) -> list[RankedFeature]:
        prompt = (
            f"Based on the following debate transcript, score and rank all proposed features.\n\n"
            f"{debate_context}\n\n"
            f"Score each feature on the 4 dimensions (0-10 each). "
            f"Drop features that are ALREADY_PRESENT. "
            f"Features that are INCOMPATIBLE should get low fit scores but can still appear "
            f"as 'future/stretch' items.\n\n"
            f"Output a JSON object with an 'items' array containing each scored feature "
            f"matching the provided schema."
        )

        response = self._call_api(
            model=self.config.models.moderator_model,
            max_tokens=16384,
            thinking={"type": "adaptive"},
            system=SYNTHESIS_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            output_config=make_array_output_config(RankedFeature),
        )

        # Check for truncation and retry with higher limit
        if response.stop_reason == "max_tokens":
            logger.warning(f"[{self.agent_id}] Synthesis truncated at 16384, retrying with 32768...")
            response = self._call_api(
                model=self.config.models.moderator_model,
                max_tokens=32768,
                thinking={"type": "adaptive"},
                system=SYNTHESIS_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config=make_array_output_config(RankedFeature),
            )

        return self._parse_scored_features(response)

    def _parse_scored_features(self, response) -> list[RankedFeature]:
        text = _extract_text(response)
        json_str = _extract_json(text)
        try:
            data = json.loads(json_str)

            # With structured outputs, response is {"items": [...]}
            # Also handle legacy formats for robustness
            if isinstance(data, dict):
                data = data.get("items", data.get("features", data.get("ranked_features", [])))

            features = []
            for i, item in enumerate(data):
                try:
                    if isinstance(item.get("score_breakdown"), dict):
                        item["score_breakdown"] = ScoreBreakdown(**item["score_breakdown"])
                    item.setdefault("rank", i + 1)
                    item.setdefault("score", 0.0)
                    features.append(RankedFeature(**item))
                except Exception as e:
                    logger.warning(f"[{self.agent_id}] Skipping malformed feature: {e}")
            return features
        except (json.JSONDecodeError, KeyError, Exception) as e:
            logger.warning(f"[{self.agent_id}] Failed to parse scored features: {e}")
            logger.debug(f"[{self.agent_id}] Raw LLM response:\n{text[:2000]}")
            return []

    def _find_feature_name(self, feature_id: str, proposals: list[DebateMessage]) -> str:
        for msg in proposals:
            for p in msg.proposals:
                if p.feature_id == feature_id:
                    return p.feature_id
        return feature_id
