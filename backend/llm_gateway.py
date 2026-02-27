"""
Centralized LLM Gateway — ALL Anthropic API calls go through here.

This is a scheduler, not just a retry wrapper. It shapes traffic
proactively so you rarely hit 429s in the first place.

Provides:
  1. Proactive headroom monitoring — reads rate limit headers from every
     successful response and backs off BEFORE hitting 429
  2. Min-interval spacing — enforces minimum seconds between any two calls
  3. Concurrency semaphore — max in-flight API calls at once
  4. Circuit breaker — stops death-spirals on repeated 429s
  5. Retry-After respect + full jitter on backoff
  6. Prompt cache (5 min TTL)

Usage:
    from backend.llm_gateway import get_gateway
    gateway = get_gateway()
    response = gateway.call(model=..., max_tokens=..., messages=...)
"""

import hashlib
import json
import logging
import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime

import anthropic

logger = logging.getLogger(__name__)


@dataclass
class GatewayConfig:
    """Rate limiting configuration."""
    max_concurrent: int = 2           # Max in-flight API calls
    min_interval: float = 1.0         # Min seconds between ANY two calls
    max_retries: int = 5              # Per-request retry limit
    max_backoff: float = 180.0        # Cap on backoff wait
    circuit_open_duration: float = 90.0   # Seconds to keep circuit open
    circuit_failure_threshold: int = 3    # Consecutive 429s to trip breaker
    cache_ttl: float = 300.0          # Prompt cache TTL (0 = disabled)
    headroom_token_threshold: int = 5000  # Back off when tokens remaining < this
    headroom_request_threshold: int = 5   # Back off when requests remaining < this


class _CircuitBreaker:
    """
    Prevents hammering the API when clearly rate-limited.
    States: CLOSED (normal) → OPEN (blocking) → HALF_OPEN (testing)
    """

    def __init__(self, failure_threshold: int, open_duration: float):
        self.failure_threshold = failure_threshold
        self.open_duration = open_duration
        self.consecutive_failures = 0
        self.state = "CLOSED"
        self.opened_at: float = 0
        self.lock = threading.Lock()

    def record_success(self):
        with self.lock:
            self.consecutive_failures = 0
            if self.state == "HALF_OPEN":
                logger.info("Circuit breaker: HALF_OPEN → CLOSED (request succeeded)")
            self.state = "CLOSED"

    def record_failure(self):
        with self.lock:
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.failure_threshold and self.state == "CLOSED":
                self.state = "OPEN"
                self.opened_at = time.monotonic()
                logger.warning(
                    f"Circuit breaker OPEN — {self.consecutive_failures} consecutive 429s. "
                    f"Blocking calls for {self.open_duration}s to let rate limit clear."
                )

    def wait_if_needed(self) -> bool:
        """
        If circuit is open, sleep until it's ready. Returns True if OK to proceed.
        """
        with self.lock:
            if self.state == "CLOSED":
                return True
            if self.state == "HALF_OPEN":
                return True  # Allow one test request
            # OPEN
            elapsed = time.monotonic() - self.opened_at
            remaining = self.open_duration - elapsed
            if remaining <= 0:
                self.state = "HALF_OPEN"
                logger.info("Circuit breaker: OPEN → HALF_OPEN (testing one request)")
                return True

        # Sleep outside the lock
        logger.info(f"Circuit breaker open — sleeping {remaining:.1f}s")
        time.sleep(remaining)

        with self.lock:
            self.state = "HALF_OPEN"
        return True


class _PromptCache:
    """Simple thread-safe in-memory cache keyed by prompt hash."""

    def __init__(self, ttl: float):
        self.ttl = ttl
        self.cache: dict[str, tuple[float, object]] = {}
        self.lock = threading.Lock()

    def _hash(self, kwargs: dict) -> str:
        key_parts = {
            "model": kwargs.get("model", ""),
            "messages": kwargs.get("messages", []),
            "system": kwargs.get("system", ""),
        }
        raw = json.dumps(key_parts, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def get(self, kwargs: dict) -> object | None:
        if self.ttl <= 0:
            return None
        h = self._hash(kwargs)
        with self.lock:
            if h in self.cache:
                ts, response = self.cache[h]
                if time.monotonic() - ts < self.ttl:
                    logger.debug(f"Cache HIT for prompt hash {h}")
                    return response
                del self.cache[h]
        return None

    def put(self, kwargs: dict, response: object):
        if self.ttl <= 0:
            return
        h = self._hash(kwargs)
        with self.lock:
            self.cache[h] = (time.monotonic(), response)
            if len(self.cache) > 100:
                now = time.monotonic()
                self.cache = {k: (t, r) for k, (t, r) in self.cache.items() if now - t < self.ttl}


class _HeadroomMonitor:
    """
    Reads Anthropic rate limit headers from every successful response
    and proactively slows down BEFORE hitting 429.

    Key headers:
      anthropic-ratelimit-requests-remaining
      anthropic-ratelimit-requests-reset
      anthropic-ratelimit-tokens-remaining
      anthropic-ratelimit-tokens-reset
      anthropic-ratelimit-input-tokens-remaining
      anthropic-ratelimit-input-tokens-reset
    """

    def __init__(self, token_threshold: int, request_threshold: int):
        self.token_threshold = token_threshold
        self.request_threshold = request_threshold
        self.lock = threading.Lock()
        # Latest observed values
        self.requests_remaining: int | None = None
        self.tokens_remaining: int | None = None
        self.input_tokens_remaining: int | None = None
        self.requests_reset: str | None = None
        self.tokens_reset: str | None = None

    def update_from_response(self, response: anthropic.types.Message):
        """Extract rate limit headers from the raw HTTP response."""
        try:
            # The response object has _response with headers
            headers = None
            if hasattr(response, '_response') and response._response is not None:
                headers = response._response.headers
            elif hasattr(response, 'response') and response.response is not None:
                headers = response.response.headers

            if not headers:
                return

            with self.lock:
                val = headers.get('anthropic-ratelimit-requests-remaining')
                if val is not None:
                    self.requests_remaining = int(val)
                    self.requests_reset = headers.get('anthropic-ratelimit-requests-reset')

                val = headers.get('anthropic-ratelimit-tokens-remaining')
                if val is not None:
                    self.tokens_remaining = int(val)
                    self.tokens_reset = headers.get('anthropic-ratelimit-tokens-reset')

                val = headers.get('anthropic-ratelimit-input-tokens-remaining')
                if val is not None:
                    self.input_tokens_remaining = int(val)

        except (ValueError, AttributeError, TypeError) as e:
            logger.debug(f"Failed to parse rate limit headers: {e}")

    def get_recommended_delay(self) -> float:
        """
        Returns recommended delay in seconds based on current headroom.
        0.0 = plenty of headroom, go ahead.
        >0 = you're running low, slow down.
        """
        with self.lock:
            delay = 0.0

            # Check request headroom
            if self.requests_remaining is not None:
                if self.requests_remaining <= 0:
                    # Completely exhausted — wait for reset
                    wait = self._seconds_until_reset(self.requests_reset)
                    delay = max(delay, wait if wait > 0 else 30.0)
                    logger.warning(f"Request headroom ZERO — waiting {delay:.1f}s for reset")
                elif self.requests_remaining < self.request_threshold:
                    # Running low — proportional slowdown
                    slow = max(2.0, 10.0 / max(self.requests_remaining, 1))
                    delay = max(delay, slow)
                    logger.info(
                        f"Request headroom low: {self.requests_remaining} remaining, "
                        f"adding {slow:.1f}s delay"
                    )

            # Check token headroom (ITPM is usually the binding constraint)
            if self.input_tokens_remaining is not None and self.input_tokens_remaining < self.token_threshold:
                slow = max(3.0, 15.0 / max(self.input_tokens_remaining / 1000, 1))
                delay = max(delay, slow)
                logger.info(
                    f"Input token headroom low: {self.input_tokens_remaining} remaining, "
                    f"adding {slow:.1f}s delay"
                )
            elif self.tokens_remaining is not None and self.tokens_remaining < self.token_threshold:
                slow = max(3.0, 15.0 / max(self.tokens_remaining / 1000, 1))
                delay = max(delay, slow)
                logger.info(
                    f"Token headroom low: {self.tokens_remaining} remaining, "
                    f"adding {slow:.1f}s delay"
                )

            return delay

    def _seconds_until_reset(self, reset_str: str | None) -> float:
        """Parse ISO 8601 reset time and return seconds from now."""
        if not reset_str:
            return 0
        try:
            # Handle format like "2026-02-27T00:59:30Z"
            reset_time = datetime.fromisoformat(reset_str.replace('Z', '+00:00'))
            from datetime import timezone
            now = datetime.now(timezone.utc)
            delta = (reset_time - now).total_seconds()
            return max(0, delta)
        except (ValueError, TypeError):
            return 0

    def status(self) -> dict:
        """Return current headroom status for debugging."""
        with self.lock:
            return {
                "requests_remaining": self.requests_remaining,
                "tokens_remaining": self.tokens_remaining,
                "input_tokens_remaining": self.input_tokens_remaining,
            }


class LLMGateway:
    """
    Centralized gateway for all Anthropic API calls.
    Shapes traffic proactively so you rarely hit 429s.
    """

    def __init__(self, config: GatewayConfig | None = None):
        self.config = config or GatewayConfig()
        self.client = anthropic.Anthropic(max_retries=0)  # We handle retries ourselves
        self.semaphore = threading.Semaphore(self.config.max_concurrent)
        self.breaker = _CircuitBreaker(
            self.config.circuit_failure_threshold,
            self.config.circuit_open_duration,
        )
        self.cache = _PromptCache(self.config.cache_ttl)
        self.headroom = _HeadroomMonitor(
            self.config.headroom_token_threshold,
            self.config.headroom_request_threshold,
        )

        # Minimum interval enforcement
        self._last_call_time: float = 0
        self._interval_lock = threading.Lock()

        self._stats = {
            "total": 0, "cached": 0, "retries": 0,
            "circuit_waits": 0, "headroom_delays": 0,
        }
        self._stats_lock = threading.Lock()

        # Optional callback for rate limit waits — allows SSE progress updates
        # Signature: on_rate_limit_wait(wait_seconds: float, attempt: int, max_attempts: int)
        self.on_rate_limit_wait: callable | None = None

    def call(self, **kwargs) -> anthropic.types.Message:
        """
        Make an Anthropic API call through the gateway.
        Handles: spacing → headroom check → circuit breaker → semaphore → retry.
        """
        # 1. Check cache first
        cached = self.cache.get(kwargs)
        if cached is not None:
            with self._stats_lock:
                self._stats["cached"] += 1
            return cached

        with self._stats_lock:
            self._stats["total"] += 1

        for attempt in range(self.config.max_retries + 1):
            # 2. Circuit breaker — sleep if open, then proceed
            self.breaker.wait_if_needed()

            # 3. Proactive headroom check — slow down before hitting 429
            headroom_delay = self.headroom.get_recommended_delay()
            if headroom_delay > 0:
                with self._stats_lock:
                    self._stats["headroom_delays"] += 1
                time.sleep(headroom_delay)

            # 4. Enforce minimum interval between any two calls
            self._enforce_min_interval()

            # 5. Concurrency control
            self.semaphore.acquire()
            try:
                response = self.client.messages.create(**kwargs)

                # 6. Update headroom from response headers
                self.headroom.update_from_response(response)
                hs = self.headroom.status()
                if hs["requests_remaining"] is not None:
                    logger.info(
                        f"Headroom: requests={hs['requests_remaining']}, "
                        f"tokens={hs['tokens_remaining']}, "
                        f"input_tokens={hs['input_tokens_remaining']}"
                    )

                self.breaker.record_success()
                self.cache.put(kwargs, response)
                return response

            except anthropic.BadRequestError:
                raise  # Non-retryable

            except anthropic.RateLimitError as e:
                self.breaker.record_failure()
                with self._stats_lock:
                    self._stats["retries"] += 1

                if attempt >= self.config.max_retries:
                    raise

                # Respect Retry-After header first, then full jitter backoff
                retry_after = self._extract_retry_after(e)
                if retry_after:
                    # Retry-After + small random jitter (0 to 2s)
                    wait = retry_after + random.uniform(0, 2)
                    logger.warning(
                        f"429 (attempt {attempt + 1}/{self.config.max_retries + 1}), "
                        f"Retry-After={retry_after:.0f}s, sleeping {wait:.1f}s"
                    )
                else:
                    # Full jitter: random between 0 and exponential cap
                    # This is AWS-recommended "Full Jitter" algorithm
                    cap = min(self.config.max_backoff, 2 ** (attempt + 1))
                    wait = random.uniform(0, cap)
                    logger.warning(
                        f"429 (attempt {attempt + 1}/{self.config.max_retries + 1}), "
                        f"full jitter backoff {wait:.1f}s (cap={cap:.0f}s)"
                    )

                # Notify caller about the wait (for SSE progress updates)
                if self.on_rate_limit_wait:
                    try:
                        self.on_rate_limit_wait(wait, attempt + 1, self.config.max_retries + 1)
                    except Exception:
                        pass  # Don't let callback errors break retry logic

                time.sleep(wait)

            except anthropic.APIError as e:
                # Server errors (500, 503) — retry with backoff
                if attempt >= self.config.max_retries:
                    raise
                cap = min(self.config.max_backoff, 2 ** (attempt + 1))
                wait = random.uniform(0, cap)
                logger.warning(f"API error ({e}), retrying in {wait:.1f}s...")
                time.sleep(wait)

            finally:
                self.semaphore.release()

        raise RuntimeError("Exhausted all retries")

    def _enforce_min_interval(self):
        """Ensure at least min_interval seconds between any two API calls."""
        with self._interval_lock:
            now = time.monotonic()
            elapsed = now - self._last_call_time
            wait = self.config.min_interval - elapsed
            if wait > 0:
                time.sleep(wait)
            self._last_call_time = time.monotonic()

    def _extract_retry_after(self, error: anthropic.RateLimitError) -> float | None:
        """Extract Retry-After header from the 429 error response."""
        try:
            if hasattr(error, 'response') and error.response is not None:
                retry_after = error.response.headers.get('retry-after')
                if retry_after:
                    return float(retry_after)
        except (ValueError, AttributeError):
            pass
        return None

    def stats(self) -> dict:
        """Return gateway statistics."""
        with self._stats_lock:
            s = dict(self._stats)
        s["headroom"] = self.headroom.status()
        return s


# --- Module-level singleton ---

_gateway: LLMGateway | None = None
_gateway_lock = threading.Lock()


def init_gateway(config: GatewayConfig | None = None) -> LLMGateway:
    """Initialize (or re-initialize) the global gateway singleton."""
    global _gateway
    with _gateway_lock:
        _gateway = LLMGateway(config)
    return _gateway


def get_gateway() -> LLMGateway:
    """Get the global gateway. Initializes with defaults if not yet created."""
    global _gateway
    if _gateway is None:
        with _gateway_lock:
            if _gateway is None:
                _gateway = LLMGateway()
    return _gateway
