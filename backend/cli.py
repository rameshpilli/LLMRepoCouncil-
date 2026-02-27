#!/usr/bin/env python3
"""
RepoDebateCouncil — CLI Entry Point

Usage:
    python -m backend.cli --target <repo> --refs <repo1> [<repo2>] [<repo3>] [options]

Examples:
    python -m backend.cli \
        --target /path/to/my-agent-framework \
        --refs https://github.com/langchain-ai/langchain https://github.com/langgenius/dify

    python -m backend.cli \
        --target /path/to/my-agent-framework \
        --refs https://github.com/langchain-ai/langchain \
        --feature-map feature_map.json \
        --intent "focus on streaming and observability" \
        --dry-run
"""

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Load .env file if python-dotenv is installed
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from backend.config import AppConfig, ModelConfig, ScoringWeights, DebateConfig, MODEL_PRICING
from backend.token_tracker import init_tracker, get_tracker
from backend.repo_processor.fetcher import RepoFetcher
from backend.repo_processor.summarizer import RepoSummarizer
from backend.pipeline.round1_extraction import run_round1
from backend.pipeline.round2_debate import run_round2
from backend.pipeline.round3_synthesis import run_round3


def preflight_checks():
    """Validate environment before running anything."""
    errors = []

    if not os.environ.get("ANTHROPIC_API_KEY"):
        errors.append(
            "ANTHROPIC_API_KEY is not set.\n"
            "  Fix: export ANTHROPIC_API_KEY=sk-ant-...\n"
            "  Or:  cp .env.example .env  and fill in your key"
        )

    import shutil
    if not shutil.which("git"):
        errors.append(
            "git is not installed or not on PATH.\n"
            "  Fix: install git (https://git-scm.com/downloads)"
        )

    if errors:
        print("PREFLIGHT FAILED:\n")
        for e in errors:
            print(f"  ERROR: {e}\n")
        sys.exit(1)


def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def generate_run_id() -> str:
    return f"debate_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="RepoDebateCouncil: Competitive feature analysis for repositories",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--target", "-t", required=True, help="Target repository (GitHub URL or local path)")
    parser.add_argument("--refs", "-r", nargs="+", required=True, help="Reference repositories (1-3)")
    parser.add_argument("--feature-map", "-f", default=None, help="Path to feature_map.json for deduplication")
    parser.add_argument("--intent", default=None, help="Intent hint to steer debate priorities")
    parser.add_argument("--output-dir", "-o", default="outputs", help="Directory for output files")
    parser.add_argument("--dry-run", action="store_true", help="Estimate token usage and dollar cost")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")
    parser.add_argument("--analyst-model", default=None, help="Model for Analyst Agents")
    parser.add_argument("--target-model", default=None, help="Model for Target Agent")
    parser.add_argument("--moderator-model", default=None, help="Model for Moderator Agent")
    parser.add_argument("--weight-fit", type=float, default=None)
    parser.add_argument("--weight-criticality", type=float, default=None)
    parser.add_argument("--weight-effort", type=float, default=None)
    parser.add_argument("--weight-reference", type=float, default=None)

    args = parser.parse_args()
    if len(args.refs) > 3:
        parser.error("Maximum 3 reference repositories supported")
    return args


def build_config(args: argparse.Namespace) -> AppConfig:
    """Build AppConfig from CLI args."""
    config = AppConfig()

    if args.analyst_model:
        config.models.analyst_model = args.analyst_model
    if args.target_model:
        config.models.target_model = args.target_model
    if args.moderator_model:
        config.models.moderator_model = args.moderator_model

    if any(w is not None for w in [args.weight_fit, args.weight_criticality,
                                    args.weight_effort, args.weight_reference]):
        config.weights = ScoringWeights(
            fit=args.weight_fit or config.weights.fit,
            criticality=args.weight_criticality or config.weights.criticality,
            effort=args.weight_effort or config.weights.effort,
            reference=args.weight_reference or config.weights.reference,
        )

    config.intent_hint = args.intent
    config.debate.output_dir = args.output_dir
    config.dry_run = args.dry_run
    return config


def _estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    input_rate, output_rate = MODEL_PRICING.get(model, (5.0, 25.0))
    return (input_tokens / 1_000_000) * input_rate + (output_tokens / 1_000_000) * output_rate


def run_dry_run(target_repo, reference_repos, target_summary, reference_summaries, config):
    """Estimate token usage and dollar cost without running the debate."""
    print("\n=== DRY RUN: Token & Cost Estimate ===\n")

    total_target_chars = sum(len(c) for c in target_summary.tier1_content.values())
    total_target_chars += sum(len(ms.primary_capability) for ms in target_summary.module_summaries) * 10
    total_ref_chars = 0
    for rs in reference_summaries:
        total_ref_chars += sum(len(c) for c in rs.tier1_content.values())
        total_ref_chars += sum(len(ms.primary_capability) for ms in rs.module_summaries) * 10

    target_tokens = total_target_chars // 4
    ref_tokens = total_ref_chars // 4
    n_analysts = len(reference_repos)
    avg_input = (target_tokens + ref_tokens) // max(n_analysts + 1, 1)
    avg_output = 2000

    r1_calls = n_analysts + 1
    r1_cost = _estimate_cost(config.models.analyst_model, avg_input * r1_calls, avg_output * r1_calls)
    r2_calls = n_analysts + 1 + n_analysts
    r2_cost = _estimate_cost(config.models.target_model, avg_input * r2_calls, avg_output * r2_calls)
    r3_cost = _estimate_cost(config.models.moderator_model, avg_output * (r1_calls + r2_calls), 4000)
    total_cost = r1_cost + r2_cost + r3_cost

    print(f"Target: {target_repo} (tier {target_summary.tier}, ~{target_tokens:,} tokens)")
    for rs in reference_summaries:
        chars = sum(len(c) for c in rs.tier1_content.values())
        print(f"Ref: {rs.repo_name} (tier {rs.tier}, ~{chars // 4:,} tokens)")

    print(f"\n--- Estimated Cost ---")
    print(f"  Round 1 ({config.models.analyst_model}): ~${r1_cost:.4f}")
    print(f"  Round 2 ({config.models.target_model}): ~${r2_cost:.4f}")
    print(f"  Round 3 ({config.models.moderator_model}): ~${r3_cost:.4f}")
    print(f"  TOTAL: ~${total_cost:.4f}  ({r1_calls + r2_calls + 1} API calls)")


def main():
    args = parse_args()
    setup_logging(args.verbose)
    logger = logging.getLogger("main")

    preflight_checks()
    config = build_config(args)
    run_id = generate_run_id()
    tracker = init_tracker(config.tokens)

    logger.info(f"RepoDebateCouncil — Run ID: {run_id}")
    logger.info(f"Target: {args.target}")
    logger.info(f"References: {args.refs}")
    if config.intent_hint:
        logger.info(f"Intent: {config.intent_hint}")

    # Phase 0: Fetch and summarize repos
    logger.info("Phase 0: Fetching and summarizing repositories...")
    fetcher = RepoFetcher(config.repo_processor)
    summarizer = RepoSummarizer(config)

    target_snapshot = fetcher.fetch(args.target)
    target_summary = summarizer.summarize(target_snapshot)
    reference_summaries = []
    for ref in args.refs:
        snapshot = fetcher.fetch(ref)
        reference_summaries.append(summarizer.summarize(snapshot))

    if config.dry_run:
        run_dry_run(args.target, args.refs, target_summary, reference_summaries, config)
        return

    # Phase 1: Round 1 — Feature Extraction
    analyst_agents, target_agent, analyst_manifests, target_manifest, target_architecture = run_round1(
        reference_summaries=reference_summaries, target_summary=target_summary, config=config,
    )

    # Phase 2: Round 2 — Gap Debate
    analyst_proposals, target_evaluation, analyst_rebuttals = run_round2(
        analyst_agents=analyst_agents, target_agent=target_agent,
        target_manifest=target_manifest, target_architecture=target_architecture, config=config,
    )

    # Phase 3: Round 3 — Moderator Synthesis
    result = run_round3(
        run_id=run_id, target_repo=args.target, reference_repos=args.refs,
        target_architecture=target_architecture, target_manifest=target_manifest,
        analyst_manifests=analyst_manifests, analyst_proposals=analyst_proposals,
        target_evaluation=target_evaluation, analyst_rebuttals=analyst_rebuttals,
        config=config, feature_map_path=args.feature_map,
    )

    # Summary
    print(tracker.summary())
    print(f"\nResults saved to: {config.debate.output_dir}/{run_id}_results.json")
    print(f"Features ranked: {len(result.features)}")
    print(f"Features dropped: {len(result.dropped_features)}")
    if result.features:
        print(f"\nTop 5 features:")
        for f in result.features[:5]:
            print(f"  #{f.rank} [{f.score}] {f.name} — {f.suggested_ticket_title}")


if __name__ == "__main__":
    main()
