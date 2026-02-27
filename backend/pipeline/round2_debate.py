"""
Round 2 — Gap Debate (Sequential, structured).

1. Target Repo Agent shares manifest + architectural summary
2. Each Analyst proposes top N features as gaps
3. Target Agent responds: COMPATIBLE / INCOMPATIBLE / ALREADY_PRESENT
4. Analysts may rebut once
"""

import logging

from backend.config import AppConfig
from backend.agents.analyst_agent import AnalystAgent
from backend.agents.target_agent import TargetAgent
from backend.schemas.feature_manifest import FeatureManifest
from backend.schemas.debate_message import (
    ArchitecturalSummary,
    DebateMessage,
    TargetDebateMessage,
)

logger = logging.getLogger(__name__)


def run_round2(
    analyst_agents: list[AnalystAgent],
    target_agent: TargetAgent,
    target_manifest: FeatureManifest,
    target_architecture: ArchitecturalSummary,
    config: AppConfig,
) -> tuple[list[DebateMessage], TargetDebateMessage, list[DebateMessage | None]]:
    """
    Execute Round 2: structured gap debate.

    Returns:
        - analyst_proposals: Each analyst's gap proposals
        - target_evaluation: Target agent's verdicts on all proposals
        - analyst_rebuttals: Optional rebuttals from each analyst
    """
    logger.info(f"=== ROUND 2: Gap Debate ({len(analyst_agents)} analysts) ===")

    # Step 1: Each analyst proposes gaps
    analyst_proposals: list[DebateMessage] = []
    for agent in analyst_agents:
        logger.info(f"  [{agent.agent_id}] Proposing gaps...")
        try:
            proposals = agent.run_round2_proposals(
                target_arch=target_architecture,
                target_manifest=target_manifest,
            )
            analyst_proposals.append(proposals)
            logger.info(f"  [{agent.agent_id}] Proposed {len(proposals.proposals)} features")
        except Exception as e:
            logger.error(f"  [{agent.agent_id}] Failed to propose: {e}")
            analyst_proposals.append(
                DebateMessage(**{"from": agent.agent_id, "round": 2, "proposals": []})
            )

    total_proposals = sum(len(p.proposals) for p in analyst_proposals)
    logger.info(f"  Total proposals: {total_proposals}")

    # Step 2: Target agent evaluates all proposals
    logger.info(f"  [target_repo_agent] Evaluating proposals...")
    try:
        target_evaluation = target_agent.run_round2_evaluation(analyst_proposals)
        logger.info(
            f"  [target_repo_agent] Evaluated {len(target_evaluation.responses)} proposals"
        )
    except Exception as e:
        logger.error(f"  [target_repo_agent] Evaluation failed: {e}")
        target_evaluation = TargetDebateMessage(
            **{"from": "target_repo_agent", "round": 2, "responses": []}
        )

    # Step 3: Analysts may rebut INCOMPATIBLE verdicts (one rebuttal each)
    analyst_rebuttals: list[DebateMessage | None] = []

    # Build a lookup of verdicts per analyst
    verdict_map: dict[str, list] = {}
    for resp in target_evaluation.responses:
        # Try to find which analyst proposed this feature
        for proposals in analyst_proposals:
            for prop in proposals.proposals:
                if prop.feature_id == resp.feature_id:
                    verdict_map.setdefault(proposals.from_agent, []).append(resp)

    for agent in analyst_agents:
        agent_verdicts = verdict_map.get(agent.agent_id, [])
        if agent_verdicts and config.debate.max_rebuttals > 0:
            logger.info(f"  [{agent.agent_id}] Attempting rebuttal...")
            try:
                rebuttal = agent.run_round2_rebuttal(agent_verdicts)
                analyst_rebuttals.append(rebuttal)
                if rebuttal:
                    logger.info(f"  [{agent.agent_id}] Rebutted {len(rebuttal.proposals)} verdicts")
                else:
                    logger.info(f"  [{agent.agent_id}] No rebuttals needed")
            except Exception as e:
                logger.error(f"  [{agent.agent_id}] Rebuttal failed: {e}")
                analyst_rebuttals.append(None)
        else:
            analyst_rebuttals.append(None)

    logger.info("Round 2 complete")
    return analyst_proposals, target_evaluation, analyst_rebuttals
