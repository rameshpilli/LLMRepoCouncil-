"""
Relevance Gate — runs after Round 1 to check if reference repos
are even relevant to the target repo.

If a reference repo has zero meaningful overlap with the target's domain,
the pipeline flags it as irrelevant and optionally skips it from Round 2.
"""

import json
import logging
import time
from dataclasses import dataclass

import anthropic

from backend.config import AppConfig
from backend.llm_gateway import get_gateway
from backend.token_tracker import get_tracker
from backend.schemas.feature_manifest import FeatureManifest
from backend.schemas.debate_message import ArchitecturalSummary

logger = logging.getLogger(__name__)


@dataclass
class RelevanceResult:
    """Result of a relevance check for a single reference repo."""
    repo_name: str
    is_relevant: bool
    relevance_score: float  # 0-10
    reason: str
    shared_categories: list[str]
    recommendation: str  # "proceed", "skip", or "low_value"


@dataclass
class RelevanceGateResult:
    """Combined result for all reference repos."""
    results: list[RelevanceResult]
    all_irrelevant: bool  # True if NONE of the repos are relevant
    overall_message: str  # Message to show the user
    skipped_repos: list[str]  # Repos that should be skipped


def run_relevance_gate(
    target_manifest: FeatureManifest,
    target_architecture: ArchitecturalSummary,
    analyst_manifests: list[FeatureManifest],
    config: AppConfig,
) -> RelevanceGateResult:
    """
    Check whether each reference repo is relevant to the target.

    Uses feature category overlap and an LLM call to assess domain fit.
    """
    logger.info("=== RELEVANCE GATE: Checking reference repo relevance ===")

    gateway = get_gateway()
    results: list[RelevanceResult] = []

    # Get target's feature categories
    target_categories = {f.category.lower() for f in target_manifest.features}
    target_feature_names = [f.name for f in target_manifest.features]

    for manifest in analyst_manifests:
        # Quick heuristic: category overlap
        ref_categories = {f.category.lower() for f in manifest.features}
        shared = target_categories & ref_categories
        ref_feature_names = [f.name for f in manifest.features]

        # LLM relevance check
        prompt = (
            f"You are assessing whether a REFERENCE repository is relevant to a TARGET repository.\n\n"
            f"TARGET REPO: {target_manifest.repo}\n"
            f"- Tech stack: {', '.join(target_architecture.tech_stack)}\n"
            f"- Key patterns: {', '.join(target_architecture.key_patterns)}\n"
            f"- Features: {json.dumps(target_feature_names[:15])}\n"
            f"- Feature categories: {json.dumps(sorted(target_categories))}\n\n"
            f"REFERENCE REPO: {manifest.repo}\n"
            f"- Features: {json.dumps(ref_feature_names[:15])}\n"
            f"- Feature categories: {json.dumps(sorted(ref_categories))}\n"
            f"- Shared categories: {json.dumps(sorted(shared))}\n\n"
            f"Answer these questions:\n"
            f"1. RELEVANCE_SCORE (0-10): How relevant is this reference repo to the target? "
            f"10 = same domain and use case, 5 = overlapping tech but different domain, 0 = completely unrelated.\n"
            f"2. IS_RELEVANT (true/false): Is there enough overlap to produce useful gap analysis?\n"
            f"3. REASON: 1-2 sentences explaining why or why not.\n"
            f"4. RECOMMENDATION: 'proceed' (useful comparison), 'low_value' (marginal, some gaps may apply), or 'skip' (completely irrelevant, waste of tokens).\n\n"
            f"Respond as JSON: {{\"relevance_score\": N, \"is_relevant\": bool, \"reason\": \"...\", \"recommendation\": \"...\"}}"
        )

        try:
            response = gateway.call(
                model=config.models.summarizer_model,  # Use cheaper model for this
                max_tokens=300,
                messages=[{"role": "user", "content": prompt}],
            )

            text = response.content[0].text.strip()
            # Extract JSON
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0].strip()
            elif "```" in text:
                text = text.split("```")[1].split("```")[0].strip()

            data = json.loads(text)
            result = RelevanceResult(
                repo_name=manifest.repo,
                is_relevant=data.get("is_relevant", True),
                relevance_score=float(data.get("relevance_score", 5)),
                reason=data.get("reason", ""),
                shared_categories=sorted(shared),
                recommendation=data.get("recommendation", "proceed"),
            )
        except Exception as e:
            logger.warning(f"Relevance check failed for {manifest.repo}: {e}")
            # Default to relevant if check fails
            result = RelevanceResult(
                repo_name=manifest.repo,
                is_relevant=True,
                relevance_score=5.0,
                reason=f"Relevance check failed ({e}), defaulting to relevant",
                shared_categories=sorted(shared),
                recommendation="proceed",
            )

        results.append(result)
        logger.info(
            f"  {manifest.repo}: score={result.relevance_score}, "
            f"relevant={result.is_relevant}, recommendation={result.recommendation}"
        )

    # Determine overall result
    skipped = [r.repo_name for r in results if r.recommendation == "skip"]
    all_irrelevant = all(r.recommendation == "skip" for r in results)

    if all_irrelevant:
        overall_message = (
            "None of the reference repositories are relevant to your target repo. "
            "They operate in different domains or use cases. "
            "Consider choosing reference repos that are closer to your target's problem space."
        )
    elif skipped:
        overall_message = (
            f"{len(skipped)} reference repo(s) flagged as irrelevant and will be skipped: "
            f"{', '.join(skipped)}. Proceeding with the remaining repos."
        )
    else:
        overall_message = "All reference repos are relevant. Proceeding with full debate."

    gate_result = RelevanceGateResult(
        results=results,
        all_irrelevant=all_irrelevant,
        overall_message=overall_message,
        skipped_repos=skipped,
    )

    logger.info(f"Relevance gate: {overall_message}")
    return gate_result
