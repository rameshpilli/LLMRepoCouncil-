"""
Analyst Agent (Section 3.1 of spec).

One instantiation per reference repo. Responsible for:
  - Round 1: Producing a structured feature manifest from the assigned repo
  - Round 2: Proposing top N features as gaps, arguing for relevance, rebutting once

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
    DebateMessage,
    DebateProposal,
    ArchitecturalSummary,
    TargetResponse,
    CompatibilityVerdict,
)
from backend.schemas.json_schemas import make_output_config

logger = logging.getLogger(__name__)

FEATURE_CATEGORIES = [
    "memory", "tool-use", "streaming", "observability",
    "multi-agent coordination", "error handling / retries",
    "persistence", "human-in-the-loop", "evaluation / testing",
    "security", "deployment", "extensibility / plugins",
]

ROUND1_SYSTEM_PROMPT = """You are an expert software analyst agent. You are assigned to analyze a single reference repository and extract its features into a structured manifest.

Your output MUST be valid JSON matching the provided schema.

Standard categories: """ + ", ".join(FEATURE_CATEGORIES) + """

IMPORTANT — Go beyond the README. Analyze the ACTUAL CODE to identify features:
- Look at imports, decorators, class hierarchies, and function signatures to infer capabilities
- Detect patterns like middleware, event handlers, retry logic, caching layers, auth guards
- Identify API endpoints, CLI commands, configuration options, and plugin hooks
- Note testing strategies (unit, integration, e2e), CI/CD patterns, and deployment configs
- If the code has features NOT mentioned in the README, still include them
- If the README claims features that the code doesn't implement, note them as "experimental" maturity

You may add custom categories if a feature doesn't fit the standard ones.
Be thorough but precise. Focus on user-facing capabilities AND architectural capabilities.
Each feature should be distinct — don't create overlapping entries."""


def _extract_text(response) -> str:
    """Pull the text content from an Anthropic response."""
    for block in response.content:
        if block.type == "text":
            return block.text
    return ""


def _extract_json(text: str) -> str:
    """Pull JSON out of a response that may have markdown fences."""
    if "```json" in text:
        return text.split("```json")[1].split("```")[0].strip()
    if "```" in text:
        return text.split("```")[1].split("```")[0].strip()
    return text.strip()


class AnalystAgent:
    """Analyst Agent: analyzes one reference repository."""

    def __init__(self, repo_summary: RepoSummary, config: AppConfig | None = None):
        self.repo_summary = repo_summary
        self.config = config or default_config
        self.gateway = get_gateway()
        self.agent_id = f"analyst_{repo_summary.repo_name}"
        self.manifest: FeatureManifest | None = None

        # Register with token tracker
        get_tracker().register_agent(
            self.agent_id,
            model=self.config.models.analyst_model,
            budget=self.config.tokens.analyst_budget,
        )

    def _call_api(self, **kwargs):
        """Call the Anthropic API via the centralized gateway with token tracking."""
        response = self.gateway.call(**kwargs)
        get_tracker().record_usage(self.agent_id, response)
        return response

    def run_round1(self) -> FeatureManifest:
        """Round 1: Feature Extraction with structured output enforcement."""
        logger.info(f"[{self.agent_id}] Starting Round 1 feature extraction")

        context = self._build_context()
        prompt = (
            f"Analyze the following repository summary for '{self.repo_summary.repo_name}' "
            f"and extract ALL notable features into a structured manifest.\n\n"
            f"{context}\n\n"
            f"Produce your output as a single JSON object matching the provided schema. "
            f"Include as many features as you can identify (aim for 5-20). "
            f"Use evidence paths from the file listing where possible."
        )
        if self.config.intent_hint:
            prompt += f"\n\nNote: The user is especially interested in: {self.config.intent_hint}"

        response = self._call_api(
            model=self.config.models.analyst_model,
            max_tokens=8192,
            thinking={"type": "enabled", "budget_tokens": 3000},
            system=ROUND1_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            output_config=make_output_config(FeatureManifest),
        )

        # Check for truncation (stop_reason == "max_tokens") and retry with higher limit
        if response.stop_reason == "max_tokens":
            logger.warning(f"[{self.agent_id}] Response truncated at 8192 tokens, retrying with 16384...")
            response = self._call_api(
                model=self.config.models.analyst_model,
                max_tokens=16384,
                thinking={"type": "enabled", "budget_tokens": 3000},
                system=ROUND1_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config=make_output_config(FeatureManifest),
            )

        manifest = self._parse_manifest_response(response)
        self.manifest = manifest
        logger.info(f"[{self.agent_id}] Extracted {len(manifest.features)} features")
        return manifest

    def run_crosscheck(
        self,
        other_manifests: list[FeatureManifest],
    ) -> FeatureManifest:
        """
        Cross-check: after Round 1, each analyst sees other analysts' manifests
        and removes duplicate/overlapping features from its own manifest.

        Returns an updated (deduplicated) manifest.
        """
        if not self.manifest or not other_manifests:
            return self.manifest or FeatureManifest(repo=self.repo_summary.repo_name)

        # Build a summary of other analysts' features
        other_features = []
        for m in other_manifests:
            for f in m.features:
                other_features.append({"repo": m.repo, "id": f.id, "name": f.name, "category": f.category})

        prompt = (
            f"You are the analyst for '{self.repo_summary.repo_name}'.\n\n"
            f"YOUR features (from Round 1):\n"
            f"{json.dumps([{'id': f.id, 'name': f.name, 'category': f.category, 'description': f.description} for f in self.manifest.features], indent=2)}\n\n"
            f"OTHER ANALYSTS' features:\n"
            f"{json.dumps(other_features, indent=2)}\n\n"
            f"Review your feature list and REMOVE any features that are DUPLICATES or "
            f"SUBSTANTIALLY OVERLAP with features already claimed by other analysts. "
            f"If two analysts found the same feature, the one with better evidence should keep it.\n\n"
            f"Return your UPDATED manifest with only the features YOU should own. "
            f"Keep the same schema — don't change feature IDs or descriptions, just remove duplicates."
        )

        try:
            response = self._call_api(
                model=self.config.models.analyst_model,
                max_tokens=8192,
                system="You deduplicate features across analysts. Return a valid FeatureManifest JSON.",
                messages=[{"role": "user", "content": prompt}],
                output_config=make_output_config(FeatureManifest),
            )

            # Check for truncation and retry with higher limit
            if response.stop_reason == "max_tokens":
                logger.warning(f"[{self.agent_id}] Cross-check truncated at 8192, retrying with 16384...")
                response = self._call_api(
                    model=self.config.models.analyst_model,
                    max_tokens=16384,
                    system="You deduplicate features across analysts. Return a valid FeatureManifest JSON.",
                    messages=[{"role": "user", "content": prompt}],
                    output_config=make_output_config(FeatureManifest),
                )

            updated = self._parse_manifest_response(response)
            removed = len(self.manifest.features) - len(updated.features)
            if removed > 0:
                logger.info(f"[{self.agent_id}] Cross-check removed {removed} duplicate features")
            self.manifest = updated
            return updated
        except Exception as e:
            logger.warning(f"[{self.agent_id}] Cross-check failed, keeping original manifest: {e}")
            return self.manifest

    def run_round2_proposals(
        self,
        target_arch: ArchitecturalSummary,
        target_manifest: FeatureManifest,
    ) -> DebateMessage:
        """Round 2: Propose top N features as gaps against the target repo."""
        if not self.manifest:
            raise RuntimeError(f"[{self.agent_id}] Must run Round 1 before Round 2")

        logger.info(f"[{self.agent_id}] Starting Round 2 proposals")
        target_feature_names = {f.name.lower() for f in target_manifest.features}
        candidate_features = [
            f for f in self.manifest.features
            if f.name.lower() not in target_feature_names
        ]
        candidates = candidate_features[:self.config.debate.max_proposals_per_analyst]

        prompt = (
            f"You are the analyst for '{self.repo_summary.repo_name}'.\n\n"
            f"TARGET REPO ARCHITECTURE:\n"
            f"- Tech stack: {', '.join(target_arch.tech_stack)}\n"
            f"- Key patterns: {', '.join(target_arch.key_patterns)}\n"
            f"- Constraints: {', '.join(target_arch.constraints)}\n"
            f"- Summary: {target_arch.summary}\n\n"
            f"TARGET REPO EXISTING FEATURES:\n"
            f"{json.dumps([f.name for f in target_manifest.features], indent=2)}\n\n"
            f"YOUR CANDIDATE GAP FEATURES (from {self.repo_summary.repo_name}):\n"
            f"{json.dumps([{'id': f.id, 'name': f.name, 'category': f.category, 'description': f.description, 'evidence': f.evidence} for f in candidates], indent=2)}\n\n"
            f"For each candidate feature, you MUST provide ALL of the following:\n"
            f"1. **argument**: WHY the target repo needs this feature. Be specific — reference the target's current gaps.\n"
            f"2. **benefit**: What CONCRETE BENEFIT does the target repo get? (e.g., 'reduces API response time by enabling caching', 'prevents data loss during crashes')\n"
            f"3. **expected_impact**: What CHANGES when this is implemented? Describe measurable outcomes (e.g., 'API latency drops from ~500ms to ~50ms for cached routes', 'eliminates manual restart on failure')\n"
            f"4. **implementation_hint**: HIGH-LEVEL approach — what key files/modules need to change, what patterns to follow from the reference repo\n"
            f"5. **priority_signal**: low/medium/high based on criticality\n\n"
            f"Be persuasive but grounded in evidence from both repos. Don't make vague claims.\n\n"
            f'Set the "from" field to "{self.agent_id}" and "round" to 2.'
        )
        if self.config.intent_hint:
            prompt += f"\n\nUser focus hint: {self.config.intent_hint}"

        response = self._call_api(
            model=self.config.models.analyst_model,
            max_tokens=8192,
            messages=[{"role": "user", "content": prompt}],
            output_config=make_output_config(DebateMessage),
        )

        # Check for truncation and retry with higher limit
        if response.stop_reason == "max_tokens":
            logger.warning(f"[{self.agent_id}] Round 2 proposals truncated at 8192, retrying with 16384...")
            response = self._call_api(
                model=self.config.models.analyst_model,
                max_tokens=16384,
                messages=[{"role": "user", "content": prompt}],
                output_config=make_output_config(DebateMessage),
            )

        return self._parse_debate_response(response)

    def run_round2_rebuttal(
        self,
        target_responses: list[TargetResponse],
    ) -> DebateMessage | None:
        """Round 2: Optional rebuttal to INCOMPATIBLE verdicts. One rebuttal allowed."""
        incompatible = [
            r for r in target_responses
            if r.verdict == CompatibilityVerdict.INCOMPATIBLE
        ]
        if not incompatible:
            return None

        logger.info(f"[{self.agent_id}] Rebutting {len(incompatible)} INCOMPATIBLE verdicts")
        prompt = (
            f"The target repo agent marked the following features as INCOMPATIBLE.\n"
            f"You may rebut ONCE per feature if you believe the verdict is wrong.\n\n"
            f"INCOMPATIBLE verdicts:\n"
            f"{json.dumps([{'feature_id': r.feature_id, 'reason': r.reason} for r in incompatible], indent=2)}\n\n"
            f"For each feature you want to rebut, provide a counter-argument.\n"
            f"Only rebut if you have a genuine case. It's OK to accept some verdicts.\n\n"
            f'Set the "from" field to "{self.agent_id}" and "round" to 2.'
        )
        response = self._call_api(
            model=self.config.models.analyst_model,
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}],
            output_config=make_output_config(DebateMessage),
        )

        # Check for truncation and retry with higher limit
        if response.stop_reason == "max_tokens":
            logger.warning(f"[{self.agent_id}] Rebuttal truncated at 4096, retrying with 8192...")
            response = self._call_api(
                model=self.config.models.analyst_model,
                max_tokens=8192,
                messages=[{"role": "user", "content": prompt}],
                output_config=make_output_config(DebateMessage),
            )

        return self._parse_debate_response(response)

    def _build_context(self) -> str:
        """Build context with aggressive token management.

        Target: keep total context under ~60k tokens (~240k chars) to avoid
        draining the per-minute token bucket with a single call.
        """
        parts = []
        char_budget = 200_000  # ~50k tokens — leaves room for system prompt + output
        chars_used = 0

        if self.repo_summary.tier1_content:
            parts.append("=== KEY FILES (Tier 1) ===")
            # Prioritize README and config files (most informative per char)
            priority_keys = ["README", "readme", "pyproject", "package.json", "Cargo.toml", "go.mod"]
            sorted_files = sorted(
                self.repo_summary.tier1_content.items(),
                key=lambda kv: (0 if any(p in kv[0] for p in priority_keys) else 1, kv[0]),
            )
            for path, content in sorted_files:
                max_chars = 3000  # Down from 5000 — still captures key structure
                truncated = content[:max_chars] + "\n[...truncated]" if len(content) > max_chars else content
                entry = f"\n--- {path} ---\n{truncated}"
                if chars_used + len(entry) > char_budget:
                    parts.append(f"\n[...{len(sorted_files) - len([p for p in parts if '---' in p])} more files omitted for token budget]")
                    break
                parts.append(entry)
                chars_used += len(entry)

        if self.repo_summary.module_summaries:
            parts.append("\n=== MODULE SUMMARIES ===")
            for ms in self.repo_summary.module_summaries:
                # Truncate very long capability descriptions from LLM summarizer
                capability = ms.primary_capability[:500] if ms.primary_capability else ""
                entry = (
                    f"\n[{ms.module_path}] {capability}\n"
                    f"  Key files: {', '.join(ms.key_files[:5])}"
                )
                if chars_used + len(entry) > char_budget:
                    break
                parts.append(entry)
                chars_used += len(entry)

        logger.info(f"[{self.agent_id}] Context size: {chars_used:,} chars (~{chars_used // 4:,} tokens)")
        return "\n".join(parts)

    def _parse_manifest_response(self, response) -> FeatureManifest:
        text = _extract_text(response)
        json_str = _extract_json(text)
        try:
            data = json.loads(json_str)
            return FeatureManifest(**data)
        except (json.JSONDecodeError, KeyError, Exception) as e:
            logger.warning(f"[{self.agent_id}] Failed to parse manifest JSON: {e}")
            logger.debug(f"[{self.agent_id}] Raw LLM response:\n{text[:2000]}")
            return FeatureManifest(repo=self.repo_summary.repo_name, features=[])

    def _parse_debate_response(self, response) -> DebateMessage:
        text = _extract_text(response)
        json_str = _extract_json(text)
        try:
            data = json.loads(json_str)
            return DebateMessage(**data)
        except (json.JSONDecodeError, KeyError, Exception) as e:
            logger.warning(f"[{self.agent_id}] Failed to parse debate JSON: {e}")
            logger.debug(f"[{self.agent_id}] Raw LLM response:\n{text[:2000]}")
            return DebateMessage(**{"from": self.agent_id, "round": 2, "proposals": []})
