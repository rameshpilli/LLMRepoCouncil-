# RepoDebateCouncil

A multi-agent pipeline that analyzes reference GitHub repositories against your target repo, debates feature gaps across structured rounds, and produces a prioritized list of features to adopt.

## Quick Start

```bash
# 1. Install dependencies
pip install -e .
# or: uv sync

# 2. Set your API key
cp .env.example .env
# Edit .env and add your ANTHROPIC_API_KEY

# 3. Run a debate (CLI)
python -m backend.cli \
    --target https://github.com/your-org/your-repo \
    --refs https://github.com/org/reference-repo-1 \
          https://github.com/org/reference-repo-2

# Or launch the full web UI
./start.sh
```

## How It Works

```
User Input (target repo + 1-3 reference repos)
    │
    ▼
Phase 0: Fetch & Summarize Repos
    │   Clone repos, load key files, summarize large codebases
    ▼
Round 1: Feature Extraction (Parallel)
    │   Analyst agents extract features from each reference repo
    │   Target agent catalogs existing features + architecture
    ▼
Round 2: Gap Debate (Sequential)
    │   Analysts propose missing features
    │   Target evaluates: COMPATIBLE / INCOMPATIBLE / ALREADY_PRESENT
    │   Analysts may rebut INCOMPATIBLE verdicts (1 rebuttal max)
    ▼
Round 3: Moderator Synthesis
        Scores on fit, criticality, effort, reference signal
        Deduplicates against your backlog
        Outputs ranked feature list with ticket suggestions
```

## Running

**CLI mode** — run a debate from the terminal:

```bash
python -m backend.cli \
    --target /path/to/your-repo \
    --refs https://github.com/org/repo1 https://github.com/org/repo2

# With feature map dedup and intent steering
python -m backend.cli \
    --target /path/to/your-repo \
    --refs https://github.com/org/repo1 \
    --feature-map feature_map.json \
    --intent "focus on streaming and observability"

# Dry run (estimate costs before running)
python -m backend.cli \
    --target /path/to/your-repo \
    --refs https://github.com/org/repo1 \
    --dry-run
```

**Web UI** — launch the backend + React frontend:

```bash
# Install frontend deps (first time only)
cd frontend && npm install && cd ..

# Start both servers
./start.sh
# Backend:  http://localhost:8001
# Frontend: http://localhost:5173
```

## Project Structure

```
multi-debate-agent/
├── start.sh                    # Launches backend + frontend
├── pyproject.toml              # Python deps (pip install -e . / uv sync)
├── main.py                     # Stub — prints usage
├── .env.example                # Required: ANTHROPIC_API_KEY
│
├── backend/                    # All Python code
│   ├── main.py                 # FastAPI server (port 8001) with SSE streaming
│   ├── cli.py                  # CLI entry point (python -m backend.cli)
│   ├── config.py               # Dataclass configs, model pricing, defaults
│   ├── token_tracker.py        # Per-agent token/cost tracking
│   ├── agents/
│   │   ├── analyst_agent.py    # One per reference repo (Sonnet 4.5)
│   │   ├── target_agent.py     # Defends target repo (Sonnet 4.5)
│   │   └── moderator_agent.py  # Scores & ranks (Opus 4.6)
│   ├── pipeline/
│   │   ├── round1_extraction.py
│   │   ├── round2_debate.py
│   │   └── round3_synthesis.py
│   ├── repo_processor/
│   │   ├── fetcher.py          # Git clone, tiered file loading, caching
│   │   ├── summarizer.py       # Tier 3 parallel LLM summarization
│   │   └── deduplicator.py     # Jaccard similarity dedup
│   └── schemas/
│       ├── feature_manifest.py # Pydantic models: Feature, FeatureManifest
│       ├── debate_message.py   # Pydantic models: DebateMessage, DebateResult
│       └── json_schemas.py     # Pydantic → Anthropic structured output schemas
│
├── frontend/                   # React + Vite UI
│   ├── src/
│   │   ├── App.jsx             # Main orchestrator with SSE streaming
│   │   ├── api.js              # Backend SSE/REST client
│   │   └── components/
│   │       ├── Sidebar.jsx     # Run history list
│   │       ├── RunForm.jsx     # New debate form
│   │       ├── Round1Panel.jsx # Feature extraction results
│   │       ├── Round2Panel.jsx # Debate verdicts & proposals
│   │       └── Round3Panel.jsx # Final ranked features
│   └── package.json
│
└── data/runs/                  # Persisted run results (auto-created)
```

## Repo Processing Pipeline (How Large Repos Are Handled)

Large repositories go through a three-layer processing pipeline before the debate begins. This ensures thorough feature discovery even for massive codebases like LangChain, without sending raw source code to the expensive analyst model.

```
Fetcher (Tier 3: repos with 50k+ lines)
├── tier1_files: READMEs, pyproject.toml, __init__.py, etc. (FULL content)
├── tier2_files: (empty for Tier 3)
└── tier3_previews: first 50 lines of EVERY source file
         │
         ▼
Summarizer (Haiku — cheap, fast model)
├── Groups files by directory/module
├── Sends first 500 chars of up to 15 files per module
├── Gets back: "This module provides X, Y, Z"
└── Output: list of ModuleSummary objects (compact text)
         │
         ▼
Analyst (Sonnet — smart model)
├── Receives: tier1_files + all module summaries from above
├── Does NOT see raw source code — works from distilled summaries
└── Extracts 10-30 features into a structured manifest
```

**Why this matters:** The Summarizer layer (Haiku) reads the actual code patterns — imports, decorators, class hierarchies, API routes, middleware, test strategies — and distills them into compact capability descriptions. The Analyst then synthesizes these summaries alongside READMEs and config files to produce the feature manifest. This keeps the Analyst's token consumption manageable (targeting ~60-80k tokens instead of 130k+) while still capturing deep code-level features that aren't mentioned in documentation.

**Tier classification:**

| Tier | Size         | Strategy                                                    |
|------|--------------|-------------------------------------------------------------|
| 1    | < 10k lines  | Full source files sent directly to Analyst                  |
| 2    | 10-50k lines | Full source files grouped by directory                      |
| 3    | 50k+ lines   | LLM-summarized modules → compact summaries sent to Analyst  |

## Models

| Role             | Model              | Extended Thinking | Budget         |
|------------------|--------------------|-------------------|----------------|
| Analyst Agent    | claude-sonnet-4-5  | Enabled (3k)      | 150k tokens    |
| Target Agent     | claude-sonnet-4-5  | Enabled (4k)      | 150k tokens    |
| Moderator Agent  | claude-opus-4-6    | Adaptive          | 80k tokens     |
| Tier 3 Summarizer| claude-haiku-4-5   | None              | 20k tokens     |

## Rate Limiting & LLM Gateway

All Anthropic API calls go through a centralized `LLMGateway` (`backend/llm_gateway.py`) that shapes traffic proactively to minimize 429 rate limit errors:

- **Proactive headroom monitoring** — reads `anthropic-ratelimit-*` headers from every response and slows down before the bucket runs dry
- **Min-interval spacing** — enforces a minimum gap (default 2s) between any two API calls
- **Circuit breaker** — after consecutive 429s, blocks all calls for 90s to let the rate limit fully reset
- **Retry-After respect** — honors the server's `Retry-After` header with added jitter
- **Full jitter backoff** — AWS-recommended algorithm to prevent thundering herd
- **Prompt cache** — deduplicates identical prompts within a 5-minute window
- **Truncation detection** — if a response is cut short (`stop_reason == "max_tokens"`), automatically retries with a higher token limit

## Environment Variables

| Variable           | Required | Description                            |
|--------------------|----------|----------------------------------------|
| ANTHROPIC_API_KEY  | Yes      | Your Anthropic API key                 |
| GITHUB_PAT         | No       | GitHub PAT for private repo access     |

## Output

Results are saved to `data/runs/<run_id>.json` and include the full debate transcript, token usage, and final ranked feature list.

## Configuration

Override models, scoring weights, and more via CLI flags:

```bash
python -m backend.cli --help
```

For developer-level architecture details, see [CLAUDE.md](CLAUDE.md).
