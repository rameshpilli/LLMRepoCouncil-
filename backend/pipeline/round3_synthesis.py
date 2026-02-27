"""
Round 3 — Moderator Synthesis.

The Moderator Agent:
  1. Reads the Target Repo Agent's architectural summary
  2. Ingests all Round 2 debate outputs
  3. Loads feature_map.json if provided
  4. Scores, deduplicates, and ranks
  5. Outputs final result
"""

import json
import logging
from pathlib import Path

from backend.config import AppConfig
from backend.agents.moderator_agent import ModeratorAgent
from backend.schemas.feature_manifest import FeatureManifest
from backend.schemas.debate_message import (
    ArchitecturalSummary,
    DebateMessage,
    TargetDebateMessage,
    DebateResult,
)

logger = logging.getLogger(__name__)


def run_round3(
    run_id: str,
    target_repo: str,
    reference_repos: list[str],
    target_architecture: ArchitecturalSummary,
    target_manifest: FeatureManifest,
    analyst_manifests: list[FeatureManifest],
    analyst_proposals: list[DebateMessage],
    target_evaluation: TargetDebateMessage,
    analyst_rebuttals: list[DebateMessage | None],
    config: AppConfig,
    feature_map_path: str | None = None,
) -> DebateResult:
    """
    Execute Round 3: Moderator synthesis.

    Returns:
        - DebateResult: Final ranked output
    """
    logger.info("=== ROUND 3: Moderator Synthesis ===")

    moderator = ModeratorAgent(
        config=config,
        feature_map_path=feature_map_path,
    )

    result = moderator.synthesize(
        run_id=run_id,
        target_repo=target_repo,
        reference_repos=reference_repos,
        target_architecture=target_architecture,
        target_manifest=target_manifest,
        analyst_manifests=analyst_manifests,
        analyst_proposals=analyst_proposals,
        target_evaluation=target_evaluation,
        analyst_rebuttals=analyst_rebuttals,
    )

    # Save result to outputs directory
    output_dir = Path(config.debate.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"{run_id}_results.json"

    result_json = result.model_dump(mode="json")
    output_file.write_text(json.dumps(result_json, indent=2))
    logger.info(f"Results saved to {output_file}")

    # Print summary
    logger.info(f"\n{'=' * 60}")
    logger.info(f"DEBATE RESULTS: {run_id}")
    logger.info(f"{'=' * 60}")
    logger.info(f"Target: {target_repo}")
    logger.info(f"References: {', '.join(reference_repos)}")
    logger.info(f"Features ranked: {len(result.features)}")
    logger.info(f"Features dropped: {len(result.dropped_features)}")

    if result.features:
        logger.info(f"\nTop features:")
        for f in result.features[:5]:
            logger.info(f"  #{f.rank} [{f.score}] {f.name} ({f.category}) — {f.effort_estimate} effort")

    if result.dropped_features:
        logger.info(f"\nDropped:")
        for d in result.dropped_features[:5]:
            logger.info(f"  - {d.name}: {d.reason}")

    logger.info(f"{'=' * 60}")

    return result
