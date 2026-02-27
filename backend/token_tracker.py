"""
Token usage tracker and budget enforcer.

Wraps the Anthropic client to:
  - Track cumulative token usage per agent
  - Warn when approaching budget limits
  - Provide cost estimates
"""

import logging
from dataclasses import dataclass, field

from backend.config import MODEL_PRICING, TokenBudgets

logger = logging.getLogger(__name__)


@dataclass
class AgentUsage:
    """Cumulative token usage for one agent."""
    agent_id: str
    model: str
    budget: int
    input_tokens: int = 0
    output_tokens: int = 0
    api_calls: int = 0
    _warned: bool = field(default=False, repr=False)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def budget_used_percent(self) -> float:
        if self.budget <= 0:
            return 0.0
        return (self.total_tokens / self.budget) * 100

    @property
    def estimated_cost_usd(self) -> float:
        input_rate, output_rate = MODEL_PRICING.get(self.model, (5.0, 25.0))
        return (
            (self.input_tokens / 1_000_000) * input_rate
            + (self.output_tokens / 1_000_000) * output_rate
        )


class TokenTracker:
    """Tracks token usage across all agents in a run."""

    def __init__(self, budgets: TokenBudgets | None = None):
        self.budgets = budgets or TokenBudgets()
        self._agents: dict[str, AgentUsage] = {}

    def register_agent(self, agent_id: str, model: str, budget: int) -> None:
        """Register an agent for tracking."""
        self._agents[agent_id] = AgentUsage(
            agent_id=agent_id,
            model=model,
            budget=budget,
        )

    def record_usage(self, agent_id: str, response) -> None:
        """
        Record token usage from an API response.
        Pass the raw Anthropic Message response object.
        """
        if agent_id not in self._agents:
            logger.warning(f"Unregistered agent '{agent_id}' — usage not tracked")
            return

        usage = self._agents[agent_id]
        if hasattr(response, "usage"):
            usage.input_tokens += getattr(response.usage, "input_tokens", 0)
            usage.output_tokens += getattr(response.usage, "output_tokens", 0)
        usage.api_calls += 1

        # Budget warning
        if (
            not usage._warned
            and usage.budget > 0
            and usage.budget_used_percent >= self.budgets.warn_at_percent
        ):
            logger.warning(
                f"[{agent_id}] Token budget at {usage.budget_used_percent:.0f}% "
                f"({usage.total_tokens:,}/{usage.budget:,})"
            )
            usage._warned = True

    def get_agent_usage(self, agent_id: str) -> AgentUsage | None:
        return self._agents.get(agent_id)

    def get_total_cost(self) -> float:
        return sum(u.estimated_cost_usd for u in self._agents.values())

    def get_total_tokens(self) -> int:
        return sum(u.total_tokens for u in self._agents.values())

    def summary(self) -> str:
        """Human-readable summary of all usage."""
        lines = ["", "=== Token Usage Summary ==="]
        for usage in self._agents.values():
            lines.append(
                f"  {usage.agent_id}: "
                f"{usage.input_tokens:,} in + {usage.output_tokens:,} out = "
                f"{usage.total_tokens:,} total "
                f"({usage.budget_used_percent:.0f}% of {usage.budget:,} budget) "
                f"[{usage.api_calls} calls, ~${usage.estimated_cost_usd:.4f}]"
            )
        lines.append(f"  TOTAL: {self.get_total_tokens():,} tokens, ~${self.get_total_cost():.4f}")
        lines.append("=" * 30)
        return "\n".join(lines)


# Global tracker instance (initialized per run in main.py)
_global_tracker: TokenTracker | None = None


def get_tracker() -> TokenTracker:
    global _global_tracker
    if _global_tracker is None:
        _global_tracker = TokenTracker()
    return _global_tracker


def init_tracker(budgets: TokenBudgets | None = None) -> TokenTracker:
    global _global_tracker
    _global_tracker = TokenTracker(budgets)
    return _global_tracker
