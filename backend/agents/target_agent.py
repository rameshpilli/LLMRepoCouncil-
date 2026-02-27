"""
Target Repo Agent (Section 3.2 of spec).

Deeply reads the target repo. Acts as the "defense":
  - Round 1: Produces the target feature manifest + architectural summary
  - Round 2: Responds to each analyst proposal with COMPATIBLE/INCOMPATIBLE/ALREADY_PRESENT

Uses Anthropic structured outputs (output_config.format) to enforce
valid JSON responses matching our Pydantic schemas.
"""

import json
import logging
import time

import anthropic

from backend.config import AppConfig, default_config
from backend.llm_gateway import get_gateway
from backend.token_tracker import get_tracker
from backend.repo_processor.summarizer import RepoSummary
from backend.schemas.feature_manifest import FeatureManifest
from backend.schemas.debate_message import (
    ArchitecturalSummary,
    TargetDebateMessage,
    TargetResponse,
    TargetRound1Output,
    CompatibilityVerdict,
    DebateMessage,
)
from backend.schemas.json_schemas import make_output_config

logger = logging.getLogger(__name__)

ROUND1_SYSTEM_PROMPT = """You are the Target Repo Agent. You deeply understand the target repository — its architecture, patterns, dependencies, and existing capabilities.

Your job is to produce TWO things as a single JSON response matching the provided schema:

1. A feature manifest listing what the target repo ALREADY has
2. An architectural summary describing the repo's tech stack, patterns, and constraints

Be thorough in listing existing features — missing one means analysts may propose redundant work.
Be precise about constraints — these gate what's feasible."""


ROUND2_SYSTEM_PROMPT = """You are the Target Repo Agent defending your repository's architecture.

For each proposed feature, respond with one of:
- COMPATIBLE: This feature can be added without major restructuring
- INCOMPATIBLE: This feature conflicts with architectural constraints (explain why)
- ALREADY_PRESENT: This feature already exists in the target repo (cite evidence)

Be fair but firm. Don't reject features just because they're hard — only reject if they're truly incompatible with the architecture. Be specific about WHY something is incompatible."""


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


class TargetAgent:
    """Target Repo Agent: deeply reads and defends the target repo."""

    def __init__(self, repo_summary: RepoSummary, config: AppConfig | None = None):
        self.repo_summary = repo_summary
        self.config = config or default_config
        self.gateway = get_gateway()
        self.agent_id = "target_repo_agent"
        self.manifest: FeatureManifest | None = None
        self.architecture: ArchitecturalSummary | None = None

        get_tracker().register_agent(
            self.agent_id,
            model=self.config.models.target_model,
            budget=self.config.tokens.target_budget,
        )

    def _call_api(self, **kwargs):
        """Call the Anthropic API via the centralized gateway with token tracking."""
        response = self.gateway.call(**kwargs)
        get_tracker().record_usage(self.agent_id, response)
        return response

    def run_round1(self) -> tuple[FeatureManifest, ArchitecturalSummary]:
        """Round 1: Produce feature manifest and architectural summary with structured output."""
        logger.info(f"[{self.agent_id}] Starting Round 1 analysis of {self.repo_summary.repo_name}")

        context = self._build_context()
        prompt = (
            f"Analyze the following target repository '{self.repo_summary.repo_name}' thoroughly.\n\n"
            f"{context}\n\n"
            f"Produce:\n"
            f"1. A complete feature manifest of what this repo already has\n"
            f"2. An architectural summary covering tech stack, patterns, and constraints\n\n"
            f"Output as a single JSON object with 'manifest' and 'architecture' keys "
            f"matching the provided schema."
        )

        response = self._call_api(
            model=self.config.models.target_model,
            max_tokens=8192,
            thinking={"type": "enabled", "budget_tokens": 4000},
            system=ROUND1_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            output_config=make_output_config(TargetRound1Output),
        )

        # Check for truncation and retry with higher limit
        if response.stop_reason == "max_tokens":
            logger.warning(f"[{self.agent_id}] Response truncated at 8192 tokens, retrying with 16384...")
            response = self._call_api(
                model=self.config.models.target_model,
                max_tokens=16384,
                thinking={"type": "enabled", "budget_tokens": 4000},
                system=ROUND1_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config=make_output_config(TargetRound1Output),
            )

        manifest, architecture = self._parse_round1_response(response)
        self.manifest = manifest
        self.architecture = architecture
        logger.info(
            f"[{self.agent_id}] Found {len(manifest.features)} existing features, "
            f"tech stack: {architecture.tech_stack}"
        )
        return manifest, architecture

    def run_round2_evaluation(
        self,
        analyst_proposals: list[DebateMessage],
    ) -> TargetDebateMessage:
        """Round 2: Evaluate all analyst proposals against our architecture with structured output."""
        if not self.architecture or not self.manifest:
            raise RuntimeError(f"[{self.agent_id}] Must run Round 1 before Round 2")

        logger.info(f"[{self.agent_id}] Evaluating analyst proposals")

        all_proposals = []
        for msg in analyst_proposals:
            for prop in msg.proposals:
                all_proposals.append({
                    "from": msg.from_agent,
                    "feature_id": prop.feature_id,
                    "argument": prop.argument,
                    "priority_signal": prop.priority_signal,
                })

        prompt = (
            f"You are defending the target repo '{self.repo_summary.repo_name}'.\n\n"
            f"YOUR ARCHITECTURE:\n"
            f"- Tech stack: {', '.join(self.architecture.tech_stack)}\n"
            f"- Key patterns: {', '.join(self.architecture.key_patterns)}\n"
            f"- Constraints: {', '.join(self.architecture.constraints)}\n"
            f"- Summary: {self.architecture.summary}\n\n"
            f"YOUR EXISTING FEATURES:\n"
            f"{json.dumps([f.name for f in self.manifest.features], indent=2)}\n\n"
            f"PROPOSALS TO EVALUATE:\n"
            f"{json.dumps(all_proposals, indent=2)}\n\n"
            f"Evaluate each proposal. Set the 'from' field to 'target_repo_agent' and 'round' to 2. "
            f"Output your verdicts as JSON matching the provided schema."
        )

        response = self._call_api(
            model=self.config.models.target_model,
            max_tokens=8192,
            system=ROUND2_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            output_config=make_output_config(TargetDebateMessage),
        )

        # Check for truncation and retry with higher limit
        if response.stop_reason == "max_tokens":
            logger.warning(f"[{self.agent_id}] Round 2 evaluation truncated at 8192, retrying with 16384...")
            response = self._call_api(
                model=self.config.models.target_model,
                max_tokens=16384,
                system=ROUND2_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config=make_output_config(TargetDebateMessage),
            )

        return self._parse_round2_response(response)

    def _build_context(self) -> str:
        parts = []
        if self.repo_summary.tier1_content:
            parts.append("=== KEY FILES ===")
            for path, content in self.repo_summary.tier1_content.items():
                truncated = content[:8000] + "\n[...truncated]" if len(content) > 8000 else content
                parts.append(f"\n--- {path} ---\n{truncated}")
        if self.repo_summary.module_summaries:
            parts.append("\n=== MODULE SUMMARIES ===")
            for ms in self.repo_summary.module_summaries:
                parts.append(
                    f"\n[{ms.module_path}] {ms.primary_capability}\n"
                    f"  Key files: {', '.join(ms.key_files[:8])}"
                )
        parts.append(f"\n=== REPO STATS ===")
        parts.append(f"Total lines: {self.repo_summary.total_lines}")
        parts.append(f"Tier: {self.repo_summary.tier}")
        parts.append(f"Modules: {len(self.repo_summary.module_summaries)}")
        return "\n".join(parts)

    def _parse_round1_response(self, response) -> tuple[FeatureManifest, ArchitecturalSummary]:
        text = _extract_text(response)
        json_str = _extract_json(text)
        try:
            data = json.loads(json_str)
            # With structured outputs, data should be a valid TargetRound1Output
            manifest = FeatureManifest(**data.get("manifest", {"repo": self.repo_summary.repo_name}))
            architecture = ArchitecturalSummary(**data.get("architecture", {}))
            return manifest, architecture
        except (json.JSONDecodeError, KeyError, Exception) as e:
            logger.warning(f"[{self.agent_id}] Failed to parse Round 1 JSON: {e}")
            logger.debug(f"[{self.agent_id}] Raw LLM response:\n{text[:2000]}")
            return (
                FeatureManifest(repo=self.repo_summary.repo_name),
                ArchitecturalSummary(summary="Parse failed — no architectural data available"),
            )

    def _parse_round2_response(self, response) -> TargetDebateMessage:
        text = _extract_text(response)
        json_str = _extract_json(text)
        try:
            data = json.loads(json_str)
            return TargetDebateMessage(**data)
        except (json.JSONDecodeError, KeyError, Exception) as e:
            logger.warning(f"[{self.agent_id}] Failed to parse Round 2 JSON: {e}")
            logger.debug(f"[{self.agent_id}] Raw LLM response:\n{text[:2000]}")
            return TargetDebateMessage(**{"from": self.agent_id, "round": 2, "responses": []})
