"""
RepoDebateCouncil — FastAPI Server

Provides a web API with Server-Sent Events (SSE) streaming
so the frontend can display each debate stage as it completes.

Run:
    python -m backend.main
"""

import asyncio
import json
import logging
import os
import queue
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# Load .env
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from backend.config import AppConfig, default_config
from backend.llm_gateway import init_gateway, get_gateway, GatewayConfig
from backend.token_tracker import init_tracker, get_tracker
from backend.repo_processor.fetcher import RepoFetcher
from backend.repo_processor.summarizer import RepoSummarizer
from backend.pipeline.round3_synthesis import run_round3
from backend.pipeline.relevance_gate import run_relevance_gate
from backend.schemas.feature_manifest import FeatureManifest

logger = logging.getLogger(__name__)

app = FastAPI(
    title="RepoDebateCouncil",
    description="Competitive feature analysis via multi-agent debate",
    version="0.1.0",
)

# CORS origins — configurable via CORS_ORIGINS env var (comma-separated).
# Defaults to localhost dev servers. In K8s, set to your frontend ingress URL.
_default_origins = ["http://localhost:5173", "http://localhost:3000"]
_cors_origins = os.environ.get("CORS_ORIGINS", "").strip()
cors_origins = [o.strip() for o in _cors_origins.split(",") if o.strip()] if _cors_origins else _default_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----- Storage -----

DATA_DIR = Path("data/runs")
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _save_run(run_id: str, data: dict):
    (DATA_DIR / f"{run_id}.json").write_text(json.dumps(data, indent=2, default=str))


def _load_run(run_id: str) -> dict | None:
    path = DATA_DIR / f"{run_id}.json"
    if path.exists():
        return json.loads(path.read_text())
    return None


# ----- Active run cancellation registry -----
# Maps run_id → threading.Event (set = cancelled)
_active_runs: dict[str, threading.Event] = {}
_active_runs_lock = threading.Lock()


# ----- Request / Response Models -----

class RunRequest(BaseModel):
    target: str = Field(..., description="Target repository (URL or local path)")
    refs: list[str] = Field(..., description="Reference repositories (1-3)")
    feature_map: str | None = None
    intent: str | None = None
    github_pat: str | None = Field(None, description="GitHub PAT for private repo access (never logged or persisted)")


class RunSummary(BaseModel):
    run_id: str
    target: str
    refs: list[str]
    created_at: str
    status: str
    feature_count: int = 0


# ----- Endpoints -----

@app.get("/")
def health():
    return {"status": "ok", "service": "repodebatecouncil"}


@app.get("/api/runs")
def list_runs() -> list[RunSummary]:
    """List all debate runs."""
    runs = []
    for path in sorted(DATA_DIR.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text())
            runs.append(RunSummary(
                run_id=data.get("run_id", path.stem),
                target=data.get("target", ""),
                refs=data.get("refs", []),
                created_at=data.get("created_at", ""),
                status=data.get("status", "unknown"),
                feature_count=len(data.get("result", {}).get("features", [])),
            ))
        except Exception:
            continue
    return runs


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    """Get a specific run with full results."""
    data = _load_run(run_id)
    if not data:
        raise HTTPException(status_code=404, detail="Run not found")
    return data


@app.post("/api/runs/cancel")
async def cancel_run():
    """Cancel the currently active run (if any)."""
    with _active_runs_lock:
        cancelled_any = False
        for rid, event in _active_runs.items():
            if not event.is_set():
                event.set()
                cancelled_any = True
                logger.info(f"Cancellation requested for run {rid}")
    return {"cancelled": cancelled_any}


@app.post("/api/runs/stream")
async def start_run_stream(request_body: RunRequest, request: Request):
    """
    Start a debate run and stream events via Server-Sent Events.
    """
    return StreamingResponse(
        _run_debate_stream(request_body, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _sse_event(event_type: str, data: dict) -> str:
    """Format a Server-Sent Event."""
    payload = json.dumps({"type": event_type, **data}, default=str)
    return f"data: {payload}\n\n"


class _SSELogHandler(logging.Handler):
    """Captures log records into a thread-safe queue for SSE streaming."""

    def __init__(self, log_queue: queue.Queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record):
        try:
            self.log_queue.put_nowait({
                "level": record.levelname,
                "logger": record.name,
                "message": self.format(record),
            })
        except queue.Full:
            pass  # Drop if full


def _drain_log_queue(log_queue: queue.Queue, stage: str) -> list[str]:
    """Drain the log queue and return SSE event strings."""
    events = []
    while True:
        try:
            entry = log_queue.get_nowait()
            events.append(_sse_event("log", {"stage": stage, **entry}))
        except queue.Empty:
            break
    return events


class _BgTask:
    """
    Wraps a long-running executor call so we can:
      1. Flush log events every ~2s while the task runs
      2. Detect cancellation and abort early
    """

    def __init__(self, coro, log_queue, stage, cancel_event: threading.Event, flush_interval=2.0):
        self.task = asyncio.ensure_future(coro)
        self.log_queue = log_queue
        self.stage = stage
        self.cancel_event = cancel_event
        self.flush_interval = flush_interval
        self.cancelled = False

    async def events(self):
        """Async generator — yields log SSE events while the bg task runs."""
        while not self.task.done():
            # Wait for either task completion or timeout
            await asyncio.wait({self.task}, timeout=self.flush_interval)

            # Drain any accumulated logs and yield them live
            for ev in _drain_log_queue(self.log_queue, self.stage):
                yield ev

            # Check if cancellation was requested
            if not self.task.done() and self.cancel_event.is_set():
                logger.info(f"Cancellation detected during {self.stage} — stopping pipeline. "
                            "Note: in-flight API call will complete in background but result is discarded.")
                self.task.cancel()
                self.cancelled = True
                yield _sse_event("progress", {
                    "stage": self.stage,
                    "agent": "system",
                    "action": "cancelled",
                    "message": "Pipeline cancelled — any in-flight LLM call will finish in the background but its result is discarded.",
                })
                return

        # Final flush after task completes — catch any last logs
        for ev in _drain_log_queue(self.log_queue, self.stage):
            yield ev

    def result(self):
        return self.task.result()


async def _run_debate_stream(request: RunRequest, http_request: Request) -> AsyncGenerator[str, None]:
    """Run the full debate pipeline, yielding SSE events at each stage."""
    config = AppConfig()
    if request.intent:
        config.intent_hint = request.intent
    if request.github_pat:
        config.repo_processor.github_pat = request.github_pat

    run_id = f"debate_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    tracker = init_tracker(config.tokens)

    # Initialize the LLM gateway — ALL API calls go through this single gateway
    # It shapes traffic proactively so we rarely hit 429s
    gateway = init_gateway(GatewayConfig(
        max_concurrent=1,            # Only 1 in-flight call at a time (safest for low-tier plans)
        min_interval=2.0,            # At least 2s between any two API calls
        max_retries=config.models.max_retries,
        circuit_open_duration=90.0,  # When tripped, wait 90s for bucket to refill
        headroom_token_threshold=10000,   # Start slowing when <10k tokens remaining
        headroom_request_threshold=5,     # Start slowing when <5 requests remaining
    ))

    # Hook up rate-limit wait callback — pushes a special log so the UI shows waiting status
    def _on_rate_limit_wait(wait_secs: float, attempt: int, max_attempts: int):
        """Called from gateway thread during rate-limit waits."""
        logger.info(
            f"Rate limited — waiting {wait_secs:.0f}s before retry "
            f"(attempt {attempt}/{max_attempts}). "
            f"This is normal for large repos that consume many tokens per call."
        )

    gateway.on_rate_limit_wait = _on_rate_limit_wait

    # Register cancellation token for this run
    cancel_event = threading.Event()
    with _active_runs_lock:
        _active_runs[run_id] = cancel_event

    # Install log capture handler on the ROOT logger so we capture
    # everything: backend.*, httpx, anthropic, etc.
    log_queue: queue.Queue = queue.Queue(maxsize=1000)
    log_handler = _SSELogHandler(log_queue)
    log_handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    log_handler.setLevel(logging.INFO)
    root_logger = logging.getLogger()  # ROOT logger — captures ALL loggers
    root_logger.addHandler(log_handler)

    # Track current stage for log tagging
    current_stage = "phase0"

    def _flush():
        """Drain captured logs and return SSE event strings."""
        return _drain_log_queue(log_queue, current_stage)

    def _bg(coro):
        """Create a background task with log flushing + cancellation detection."""
        return _BgTask(coro, log_queue, current_stage, cancel_event)

    run_data = {
        "run_id": run_id,
        "target": request.target,
        "refs": request.refs,
        "intent": request.intent,
        "created_at": datetime.now(timezone.utc).isoformat() + "Z",
        "status": "running",
        "stages": {},
    }

    _pipeline_cancelled = False

    def _handle_cancel():
        """Mark the run as cancelled and save it."""
        nonlocal _pipeline_cancelled
        _pipeline_cancelled = True
        run_data["status"] = "cancelled"
        _save_run(run_id, run_data)
        logger.info(f"Run {run_id} saved as cancelled")

    try:
        # Send run_id to frontend so it can cancel this specific run
        yield _sse_event("phase0_start", {"run_id": run_id, "message": "Fetching and summarizing repositories..."})
        await asyncio.sleep(0)

        loop = asyncio.get_event_loop()
        fetcher = RepoFetcher(config.repo_processor)
        summarizer = RepoSummarizer(config)

        # Fetch target
        yield _sse_event("progress", {"stage": "phase0", "agent": "target", "action": "cloning", "message": f"Cloning target repo: {request.target.split('/')[-1]}..."})
        await asyncio.sleep(0)
        bg = _bg(loop.run_in_executor(None, fetcher.fetch, request.target))
        async for ev in bg.events(): yield ev
        if bg.cancelled:
            _handle_cancel()
            yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
            return
        target_snapshot = bg.result()

        yield _sse_event("progress", {"stage": "phase0", "agent": "target", "action": "summarizing", "message": f"Summarizing target: {target_snapshot.total_lines:,} lines, tier {target_snapshot.tier}"})
        await asyncio.sleep(0)
        bg = _bg(loop.run_in_executor(None, summarizer.summarize, target_snapshot))
        async for ev in bg.events(): yield ev
        if bg.cancelled:
            _handle_cancel()
            yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
            return
        target_summary = bg.result()

        # Fetch each reference repo
        reference_summaries = []
        for i, ref in enumerate(request.refs):
            ref_name = ref.split("/")[-1].split("/tree/")[0] if "/" in ref else ref
            yield _sse_event("progress", {"stage": "phase0", "agent": f"ref_{i}", "action": "cloning", "message": f"Cloning reference repo: {ref_name}..."})
            await asyncio.sleep(0)
            bg = _bg(loop.run_in_executor(None, fetcher.fetch, ref))
            async for ev in bg.events(): yield ev
            if bg.cancelled:
                _handle_cancel()
                yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                return
            snapshot = bg.result()

            yield _sse_event("progress", {"stage": "phase0", "agent": f"ref_{i}", "action": "summarizing", "message": f"Summarizing {ref_name}: {snapshot.total_lines:,} lines, tier {snapshot.tier}"})
            await asyncio.sleep(0)
            bg = _bg(loop.run_in_executor(None, summarizer.summarize, snapshot))
            async for ev in bg.events(): yield ev
            if bg.cancelled:
                _handle_cancel()
                yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                return
            summary = bg.result()
            reference_summaries.append(summary)

        run_data["stages"]["phase0"] = {
            "target_tier": target_summary.tier,
            "target_lines": target_summary.total_lines,
            "refs": [{"name": rs.repo_name, "tier": rs.tier, "lines": rs.total_lines} for rs in reference_summaries],
        }
        yield _sse_event("phase0_complete", run_data["stages"]["phase0"])

        # Round 1: Feature Extraction
        current_stage = "round1"
        yield _sse_event("round1_start", {"message": "Round 1: Parallel feature extraction..."})
        await asyncio.sleep(0)

        from backend.agents.analyst_agent import AnalystAgent
        from backend.agents.target_agent import TargetAgent

        analyst_agents = [AnalystAgent(s, config) for s in reference_summaries]
        target_agent = TargetAgent(target_summary, config)

        # Run target agent
        yield _sse_event("progress", {"stage": "round1", "agent": "target", "action": "analyzing", "message": f"Target agent analyzing {target_summary.repo_name}..."})
        await asyncio.sleep(0)
        bg = _bg(loop.run_in_executor(None, target_agent.run_round1))
        async for ev in bg.events(): yield ev
        if bg.cancelled:
            _handle_cancel()
            yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
            return
        target_manifest, target_architecture = bg.result()
        yield _sse_event("progress", {"stage": "round1", "agent": "target", "action": "done", "message": f"Target: {len(target_manifest.features)} features found, tech stack: {', '.join(target_architecture.tech_stack[:3])}"})
        await asyncio.sleep(0)

        # Run each analyst agent
        analyst_manifests = []
        for i, agent in enumerate(analyst_agents):
            yield _sse_event("progress", {"stage": "round1", "agent": agent.agent_id, "action": "analyzing", "message": f"Analyst {agent.repo_summary.repo_name} extracting features..."})
            await asyncio.sleep(0)
            try:
                bg = _bg(loop.run_in_executor(None, agent.run_round1))
                async for ev in bg.events(): yield ev
                if bg.cancelled:
                    _handle_cancel()
                    yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                    return
                manifest = bg.result()
                yield _sse_event("progress", {"stage": "round1", "agent": agent.agent_id, "action": "done", "message": f"Analyst {agent.repo_summary.repo_name}: {len(manifest.features)} features extracted"})
            except Exception as e:
                for ev in _flush(): yield ev
                logger.error(f"Analyst {agent.agent_id} failed: {e}")
                manifest = FeatureManifest(repo=reference_summaries[i].repo_name)
                agent.manifest = manifest
                yield _sse_event("progress", {"stage": "round1", "agent": agent.agent_id, "action": "failed", "message": f"Analyst {agent.repo_summary.repo_name} failed: {e}"})
            analyst_manifests.append(manifest)
            await asyncio.sleep(0)

        # Cross-check if multiple analysts
        if len(analyst_agents) > 1:
            yield _sse_event("progress", {"stage": "round1", "agent": "crosscheck", "action": "deduplicating", "message": f"Cross-checking {len(analyst_agents)} analysts for duplicate features..."})
            await asyncio.sleep(0)
            pre_dedup = sum(len(m.features) for m in analyst_manifests)
            for i, agent in enumerate(analyst_agents):
                other = [m for j, m in enumerate(analyst_manifests) if j != i]
                try:
                    bg = _bg(loop.run_in_executor(None, agent.run_crosscheck, other))
                    async for ev in bg.events(): yield ev
                    if bg.cancelled:
                        _handle_cancel()
                        yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                        return
                    updated = bg.result()
                    analyst_manifests[i] = updated
                except Exception as e:
                    for ev in _flush(): yield ev
                    logger.warning(f"Cross-check failed for {agent.agent_id}: {e}")
            post_dedup = sum(len(m.features) for m in analyst_manifests)
            removed = pre_dedup - post_dedup
            yield _sse_event("progress", {"stage": "round1", "agent": "crosscheck", "action": "done", "message": f"Cross-check: removed {removed} duplicates, {post_dedup} unique features remain"})
            await asyncio.sleep(0)

        run_data["stages"]["round1"] = {
            "analyst_features": {m.repo: len(m.features) for m in analyst_manifests},
            "target_features": len(target_manifest.features),
            "target_tech_stack": target_architecture.tech_stack,
            "analyst_manifests": [m.model_dump(mode="json") for m in analyst_manifests],
            "target_manifest": target_manifest.model_dump(mode="json"),
            "architecture": target_architecture.model_dump(mode="json"),
        }
        yield _sse_event("round1_complete", run_data["stages"]["round1"])

        # Relevance Gate
        current_stage = "relevance_gate"
        yield _sse_event("relevance_gate_start", {"message": "Checking reference repo relevance..."})
        await asyncio.sleep(0)

        bg = _bg(loop.run_in_executor(None, lambda: run_relevance_gate(
            target_manifest=target_manifest,
            target_architecture=target_architecture,
            analyst_manifests=analyst_manifests,
            config=config,
        )))
        async for ev in bg.events(): yield ev
        if bg.cancelled:
            _handle_cancel()
            yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
            return
        gate_result = bg.result()

        for r in gate_result.results:
            yield _sse_event("progress", {"stage": "relevance_gate", "agent": r.repo_name, "action": r.recommendation, "message": f"{r.repo_name}: {r.relevance_score}/10 — {r.reason}"})
            await asyncio.sleep(0)

        relevance_data = {
            "results": [
                {
                    "repo_name": r.repo_name,
                    "is_relevant": r.is_relevant,
                    "relevance_score": r.relevance_score,
                    "reason": r.reason,
                    "shared_categories": r.shared_categories,
                    "recommendation": r.recommendation,
                }
                for r in gate_result.results
            ],
            "all_irrelevant": gate_result.all_irrelevant,
            "overall_message": gate_result.overall_message,
            "skipped_repos": gate_result.skipped_repos,
        }
        run_data["stages"]["relevance_gate"] = relevance_data
        yield _sse_event("relevance_gate_complete", relevance_data)

        if gate_result.all_irrelevant:
            run_data["status"] = "irrelevant"
            run_data["result"] = {"features": [], "dropped_features": [], "message": gate_result.overall_message}
            _save_run(run_id, run_data)
            yield _sse_event("complete", {"run_id": run_id, "message": gate_result.overall_message, "irrelevant": True})
            return

        if gate_result.skipped_repos:
            kept_indices = [i for i, m in enumerate(analyst_manifests) if m.repo not in gate_result.skipped_repos]
            analyst_agents = [analyst_agents[i] for i in kept_indices]
            analyst_manifests = [analyst_manifests[i] for i in kept_indices]
            yield _sse_event("progress", {"stage": "relevance_gate", "agent": "filter", "action": "done", "message": f"Skipped {len(gate_result.skipped_repos)} irrelevant repos, {len(analyst_agents)} analysts remaining"})
            await asyncio.sleep(0)

        # Round 2: Gap Debate
        current_stage = "round2"
        yield _sse_event("round2_start", {"message": "Round 2: Gap debate..."})
        await asyncio.sleep(0)

        analyst_proposals = []
        for agent in analyst_agents:
            yield _sse_event("progress", {"stage": "round2", "agent": agent.agent_id, "action": "proposing", "message": f"{agent.repo_summary.repo_name} proposing feature gaps..."})
            await asyncio.sleep(0)
            try:
                bg = _bg(loop.run_in_executor(None, lambda a=agent: a.run_round2_proposals(
                    target_arch=target_architecture, target_manifest=target_manifest,
                )))
                async for ev in bg.events(): yield ev
                if bg.cancelled:
                    _handle_cancel()
                    yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                    return
                proposals = bg.result()
                analyst_proposals.append(proposals)
                yield _sse_event("progress", {"stage": "round2", "agent": agent.agent_id, "action": "proposed", "message": f"{agent.repo_summary.repo_name}: proposed {len(proposals.proposals)} features"})
                await asyncio.sleep(0)
                yield _sse_event("debate_turn", {
                    "phase": "proposal",
                    "agent": agent.agent_id,
                    "repo_name": agent.repo_summary.repo_name,
                    "proposals": [
                        {"feature_id": p.feature_id, "argument": p.argument, "benefit": p.benefit,
                         "expected_impact": p.expected_impact, "implementation_hint": p.implementation_hint,
                         "priority_signal": p.priority_signal}
                        for p in proposals.proposals
                    ],
                })
                await asyncio.sleep(0)
            except Exception as e:
                logger.error(f"[{agent.agent_id}] Failed to propose: {e}")
                from backend.schemas.debate_message import DebateMessage
                analyst_proposals.append(DebateMessage(**{"from": agent.agent_id, "round": 2, "proposals": []}))
                yield _sse_event("progress", {"stage": "round2", "agent": agent.agent_id, "action": "failed", "message": f"{agent.repo_summary.repo_name} proposal failed: {e}"})
            await asyncio.sleep(0)

        total_proposals = sum(len(p.proposals) for p in analyst_proposals)
        yield _sse_event("progress", {"stage": "round2", "agent": "summary", "action": "proposals_done", "message": f"Total proposals: {total_proposals} features from {len(analyst_agents)} analysts"})
        await asyncio.sleep(0)

        # Target evaluates
        yield _sse_event("progress", {"stage": "round2", "agent": "target", "action": "evaluating", "message": "Target agent evaluating all proposals..."})
        await asyncio.sleep(0)
        try:
            bg = _bg(loop.run_in_executor(None, target_agent.run_round2_evaluation, analyst_proposals))
            async for ev in bg.events(): yield ev
            if bg.cancelled:
                _handle_cancel()
                yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                return
            target_evaluation = bg.result()
            compat = sum(1 for r in target_evaluation.responses if r.verdict.value == "COMPATIBLE")
            incompat = sum(1 for r in target_evaluation.responses if r.verdict.value == "INCOMPATIBLE")
            present = sum(1 for r in target_evaluation.responses if r.verdict.value == "ALREADY_PRESENT")
            yield _sse_event("progress", {"stage": "round2", "agent": "target", "action": "evaluated", "message": f"Verdicts: {compat} compatible, {incompat} incompatible, {present} already present"})
            await asyncio.sleep(0)
            yield _sse_event("debate_turn", {
                "phase": "verdict",
                "agent": "target_repo_agent",
                "repo_name": target_summary.repo_name,
                "verdicts": [
                    {"feature_id": r.feature_id, "verdict": r.verdict.value, "reason": r.reason or ""}
                    for r in target_evaluation.responses
                ],
            })
            await asyncio.sleep(0)
        except Exception as e:
            logger.error(f"Target evaluation failed: {e}")
            from backend.schemas.debate_message import TargetDebateMessage
            target_evaluation = TargetDebateMessage(**{"from": "target_repo_agent", "round": 2, "responses": []})
            yield _sse_event("progress", {"stage": "round2", "agent": "target", "action": "failed", "message": f"Target evaluation failed: {e}"})
        await asyncio.sleep(0)

        # Analyst rebuttals
        yield _sse_event("progress", {"stage": "round2", "agent": "rebuttals", "action": "starting", "message": "Analysts reviewing verdicts for rebuttals..."})
        await asyncio.sleep(0)

        verdict_map = {}
        for resp in target_evaluation.responses:
            for proposals_msg in analyst_proposals:
                for prop in proposals_msg.proposals:
                    if prop.feature_id == resp.feature_id:
                        verdict_map.setdefault(proposals_msg.from_agent, []).append(resp)

        analyst_rebuttals = []
        for agent in analyst_agents:
            agent_verdicts = verdict_map.get(agent.agent_id, [])
            if agent_verdicts and config.debate.max_rebuttals > 0:
                try:
                    bg = _bg(loop.run_in_executor(None, agent.run_round2_rebuttal, agent_verdicts))
                    async for ev in bg.events(): yield ev
                    if bg.cancelled:
                        _handle_cancel()
                        yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
                        return
                    rebuttal = bg.result()
                    analyst_rebuttals.append(rebuttal)
                    if rebuttal:
                        yield _sse_event("progress", {"stage": "round2", "agent": agent.agent_id, "action": "rebutted", "message": f"{agent.repo_summary.repo_name} rebutted {len(rebuttal.proposals)} verdicts"})
                        await asyncio.sleep(0)
                        yield _sse_event("debate_turn", {
                            "phase": "rebuttal",
                            "agent": agent.agent_id,
                            "repo_name": agent.repo_summary.repo_name,
                            "rebuttals": [
                                {"feature_id": p.feature_id, "argument": p.argument}
                                for p in rebuttal.proposals
                            ],
                        })
                        await asyncio.sleep(0)
                except Exception as e:
                    analyst_rebuttals.append(None)
            else:
                analyst_rebuttals.append(None)
            await asyncio.sleep(0)

        run_data["stages"]["round2"] = {
            "proposals": [p.model_dump(mode="json") for p in analyst_proposals],
            "evaluation": target_evaluation.model_dump(mode="json"),
            "rebuttals": [r.model_dump(mode="json") if r else None for r in analyst_rebuttals],
            "verdicts_summary": {
                "compatible": sum(1 for r in target_evaluation.responses if r.verdict.value == "COMPATIBLE"),
                "incompatible": sum(1 for r in target_evaluation.responses if r.verdict.value == "INCOMPATIBLE"),
                "already_present": sum(1 for r in target_evaluation.responses if r.verdict.value == "ALREADY_PRESENT"),
            },
        }
        yield _sse_event("round2_complete", run_data["stages"]["round2"])

        # Round 3: Moderator Synthesis
        current_stage = "round3"
        yield _sse_event("round3_start", {"message": "Round 3: Moderator scoring and synthesis..."})
        yield _sse_event("progress", {"stage": "round3", "agent": "moderator", "action": "scoring", "message": "Moderator scoring all debated features..."})
        await asyncio.sleep(0)

        bg = _bg(loop.run_in_executor(None, lambda: run_round3(
            run_id=run_id,
            target_repo=request.target,
            reference_repos=request.refs,
            target_architecture=target_architecture,
            target_manifest=target_manifest,
            analyst_manifests=analyst_manifests,
            analyst_proposals=analyst_proposals,
            target_evaluation=target_evaluation,
            analyst_rebuttals=analyst_rebuttals,
            config=config,
            feature_map_path=request.feature_map,
        )))
        async for ev in bg.events(): yield ev
        if bg.cancelled:
            _handle_cancel()
            yield _sse_event("pipeline_cancelled", {"run_id": run_id, "message": "Pipeline cancelled by user. Any in-flight API call will complete in the background but its result is discarded."})
            return
        result = bg.result()

        yield _sse_event("progress", {"stage": "round3", "agent": "moderator", "action": "done", "message": f"Synthesis complete: {len(result.features)} features ranked, {len(result.dropped_features)} dropped"})
        await asyncio.sleep(0)

        run_data["stages"]["round3"] = {
            "features_ranked": len(result.features),
            "features_dropped": len(result.dropped_features),
        }
        run_data["result"] = result.model_dump(mode="json")
        run_data["status"] = "complete"
        run_data["token_summary"] = tracker.summary()
        run_data["gateway_stats"] = get_gateway().stats()
        logger.info(f"Gateway stats: {get_gateway().stats()}")

        _save_run(run_id, run_data)

        yield _sse_event("round3_complete", {
            **run_data["stages"]["round3"],
            "result": run_data["result"],
        })
        yield _sse_event("complete", {"run_id": run_id, "token_summary": tracker.summary()})

    except Exception as e:
        logger.exception(f"Debate run failed: {e}")
        run_data["status"] = "error"
        error_msg = str(e)
        # Surface friendly message for common API errors
        if "credit balance is too low" in error_msg:
            error_msg = "Anthropic API credit balance is too low. Please add credits at console.anthropic.com and try again."
        elif "invalid_request_error" in error_msg:
            error_msg = f"Anthropic API rejected the request: {error_msg}"
        run_data["error"] = error_msg
        _save_run(run_id, run_data)
        yield _sse_event("error", {"message": error_msg})
    finally:
        # Clean up: remove log handler and deregister cancellation token
        root_logger.removeHandler(log_handler)
        with _active_runs_lock:
            _active_runs.pop(run_id, None)


def main():
    """Entry point for `repodebatecouncil-server` CLI and Dockerfile CMD."""
    import uvicorn
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8001"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
