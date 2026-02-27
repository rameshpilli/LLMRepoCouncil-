"""
Round 1 — Feature Extraction (Parallel).

All Analyst Agents and the Target Repo Agent run in parallel.
Each produces a structured feature manifest.
"""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from backend.config import AppConfig
from backend.repo_processor.summarizer import RepoSummary
from backend.agents.analyst_agent import AnalystAgent
from backend.agents.target_agent import TargetAgent
from backend.schemas.feature_manifest import FeatureManifest
from backend.schemas.debate_message import ArchitecturalSummary

logger = logging.getLogger(__name__)


def run_round1(
    reference_summaries: list[RepoSummary],
    target_summary: RepoSummary,
    config: AppConfig,
) -> tuple[list[AnalystAgent], TargetAgent, list[FeatureManifest], FeatureManifest, ArchitecturalSummary]:
    """
    Execute Round 1: parallel feature extraction.

    Returns:
        - analyst_agents: List of AnalystAgent instances (with manifests populated)
        - target_agent: TargetAgent instance (with manifest + arch populated)
        - analyst_manifests: Feature manifests from each reference repo
        - target_manifest: Feature manifest from target repo
        - target_architecture: Architectural summary of target repo
    """
    logger.info(f"=== ROUND 1: Feature Extraction ({len(reference_summaries)} analysts + 1 target) ===")

    # Create agents
    analyst_agents = [
        AnalystAgent(summary, config)
        for summary in reference_summaries
    ]
    target_agent = TargetAgent(target_summary, config)

    # Run all agents in parallel
    analyst_manifests: list[FeatureManifest] = [None] * len(analyst_agents)  # type: ignore
    target_manifest: FeatureManifest | None = None
    target_architecture: ArchitecturalSummary | None = None

    def _run_analyst(idx: int, agent: AnalystAgent) -> tuple[int, FeatureManifest]:
        manifest = agent.run_round1()
        return idx, manifest

    def _run_target(agent: TargetAgent) -> tuple[FeatureManifest, ArchitecturalSummary]:
        return agent.run_round1()

    with ThreadPoolExecutor(max_workers=len(analyst_agents) + 1) as executor:
        futures = {}

        # Submit analyst agents
        for i, agent in enumerate(analyst_agents):
            fut = executor.submit(_run_analyst, i, agent)
            futures[fut] = ("analyst", i)

        # Submit target agent
        target_fut = executor.submit(_run_target, target_agent)
        futures[target_fut] = ("target", 0)

        # Collect results
        for future in as_completed(futures):
            agent_type, idx = futures[future]
            try:
                if agent_type == "analyst":
                    i, manifest = future.result()
                    analyst_manifests[i] = manifest
                    logger.info(
                        f"  Analyst {analyst_agents[i].agent_id}: "
                        f"{len(manifest.features)} features extracted"
                    )
                else:
                    target_manifest, target_architecture = future.result()
                    logger.info(
                        f"  Target agent: {len(target_manifest.features)} features, "
                        f"arch: {target_architecture.tech_stack}"
                    )
            except Exception as e:
                logger.error(f"  Agent failed ({agent_type} {idx}): {e}")
                if agent_type == "analyst":
                    empty_manifest = FeatureManifest(
                        repo=reference_summaries[idx].repo_name
                    )
                    analyst_manifests[idx] = empty_manifest
                    # Set the agent's internal manifest so Round 2 doesn't crash
                    analyst_agents[idx].manifest = empty_manifest
                else:
                    target_manifest = FeatureManifest(repo=target_summary.repo_name)
                    target_architecture = ArchitecturalSummary(
                        summary="Analysis failed"
                    )

    # Ensure we have valid results
    assert target_manifest is not None
    assert target_architecture is not None
    assert all(m is not None for m in analyst_manifests)

    total_features = sum(len(m.features) for m in analyst_manifests) + len(target_manifest.features)
    logger.info(f"Round 1 complete: {total_features} total features extracted")

    # Cross-check: each analyst sees other analysts' manifests and deduplicates
    if len(analyst_agents) > 1:
        logger.info("=== ROUND 1.5: Analyst Cross-Check (deduplication) ===")
        for i, agent in enumerate(analyst_agents):
            other_manifests = [m for j, m in enumerate(analyst_manifests) if j != i]
            try:
                updated = agent.run_crosscheck(other_manifests)
                analyst_manifests[i] = updated
            except Exception as e:
                logger.warning(f"  Cross-check failed for {agent.agent_id}: {e}")

        deduped_total = sum(len(m.features) for m in analyst_manifests)
        removed = total_features - len(target_manifest.features) - deduped_total
        logger.info(f"Cross-check complete: {removed} duplicates removed, {deduped_total} analyst features remaining")

    return analyst_agents, target_agent, analyst_manifests, target_manifest, target_architecture
