# CLAUDE.md — Technical Architecture Notes

Developer-facing documentation for the RepoDebateCouncil system.
For user-facing docs, see README.md.

## Project Structure

```
multi-debate-agent/
├── start.sh                    # Launches backend + frontend
├── pyproject.toml              # Python deps (uv sync / pip install)
├── main.py                     # Stub — prints usage
├── .env.example                # Required: ANTHROPIC_API_KEY
│
├── backend/                    # All Python code
│   ├── main.py                 # FastAPI server (port 8001) with SSE streaming
│   ├── cli.py                  # CLI entry point (python -m backend.cli)
│   ├── config.py               # Dataclass configs, model pricing, defaults
│   ├── token_tracker.py        # Per-agent token/cost tracking (global singleton)
│   ├── agents/
│   │   ├── analyst_agent.py    # One per reference repo (Sonnet 4.5)
│   │   ├── target_agent.py     # Defends target repo (Sonnet 4.5)
│   │   └── moderator_agent.py  # Scores & ranks (Opus 4.6)
│   ├── pipeline/
│   │   ├── round1_extraction.py   # Parallel feature extraction
│   │   ├── round2_debate.py       # Proposal → evaluation → rebuttal
│   │   └── round3_synthesis.py    # Moderator scoring + dedup
│   ├── repo_processor/
│   │   ├── fetcher.py          # Git clone, tiered file loading, caching
│   │   ├── summarizer.py       # Tier 3 parallel LLM summarization
│   │   └── deduplicator.py     # Jaccard similarity dedup
│   └── schemas/
│       ├── feature_manifest.py # Pydantic: Feature, FeatureManifest, FeatureMap
│       ├── debate_message.py   # Pydantic: DebateMessage, TargetResponse, DebateResult
│       └── json_schemas.py     # Pydantic → Anthropic structured output schema converter
│
├── frontend/                   # React + Vite UI
│   ├── src/
│   │   ├── App.jsx             # Main orchestrator
│   │   ├── api.js              # Backend SSE/REST client
│   │   └── components/
│   │       ├── ChatInterface.jsx
│   │       ├── Round1Panel.jsx
│   │       ├── Round2Panel.jsx
│   │       └── Round3Panel.jsx
│   └── package.json
│
└── data/runs/                  # Persisted run results (auto-created)
```

## Data Flow

```
User Input (target repo + 1-3 reference repos)
    │
    ▼
Phase 0: Repo Fetch & Summarize
    ├── git clone (or use cache)
    ├── Tier 1: always-fetch key files (README, pyproject.toml, etc.)
    ├── Tier 2: all source files if <50k lines
    └── Tier 3: first 50 lines + LLM summarization if >50k lines (parallel)
    │
    ▼
Round 1: Feature Extraction (PARALLEL)
    ├── AnalystAgent × N  → FeatureManifest per reference repo
    └── TargetAgent × 1   → FeatureManifest + ArchitecturalSummary
    │
    ▼
Round 2: Gap Debate (SEQUENTIAL)
    ├── Each AnalystAgent proposes top-N gaps as DebateProposals
    ├── TargetAgent evaluates: COMPATIBLE / INCOMPATIBLE / ALREADY_PRESENT
    └── Each AnalystAgent may rebut INCOMPATIBLE verdicts (1 rebuttal max)
    │
    ▼
Round 3: Moderator Synthesis
    ├── Reads all Round 1 + Round 2 data
    ├── Scores each feature on 4 dimensions (fit, criticality, effort, reference)
    ├── Applies weighted scoring: 0.35 fit + 0.30 criticality + 0.20 effort + 0.15 reference
    ├── Deduplicates against feature_map.json (if provided)
    ├── Optionally deduplicates against prior run results
    └── Produces ranked DebateResult with suggested ticket titles
```

## Models Used

| Role             | Model              | Extended Thinking | Budget        |
|------------------|--------------------|-------------------|---------------|
| Analyst Agent    | claude-sonnet-4-5  | Enabled (3k)      | 80k tokens    |
| Target Agent     | claude-sonnet-4-5  | Enabled (4k)      | 100k tokens   |
| Moderator Agent  | claude-opus-4-6    | Adaptive          | 40k tokens    |
| Tier 3 Summarizer| claude-haiku-4-5   | None              | 20k tokens    |

## Structured Output Enforcement

All LLM calls use `output_config.format` with JSON schemas derived from our Pydantic models
(via `schemas/json_schemas.py`). This guarantees valid JSON at the token level — no markdown
fences, no malformed objects, no missing fields.

Schema conversion handles:
- `$defs` / `$ref` resolution (Pydantic generates these for nested models)
- `additionalProperties: false` on all objects
- Moving unsupported constraints (`ge`, `le`) to descriptions
- Alias resolution (e.g., `from_agent` → `from` in JSON)

## Running

```bash
# Backend only (CLI mode)
python -m backend.cli --target <repo> --refs <ref1> [ref2] [ref3] [--dry-run] [--verbose]

# Backend only (web server)
python -m backend.main

# Full stack (backend + frontend)
./start.sh
```

## Important: Module Imports

Backend must always be run from the project root, not from inside `backend/`.
All imports use the `backend.` prefix:

```python
# CORRECT
from backend.config import AppConfig
from backend.schemas.feature_manifest import FeatureManifest

# WRONG — will fail
from config import AppConfig
from schemas.feature_manifest import FeatureManifest
```

## Environment Variables

| Variable           | Required | Description                            |
|--------------------|----------|----------------------------------------|
| ANTHROPIC_API_KEY  | Yes      | Your Anthropic API key                 |
| GITHUB_PAT         | No       | GitHub PAT for private repo access     |

## Key Design Decisions

1. **No LangChain** — Direct Anthropic SDK for full control over prompts, thinking, and structured output.
2. **Jaccard similarity for dedup** — Lightweight MVP; swappable for embeddings later.
3. **Global token tracker** — Singleton pattern so all agents share one tracker without passing it around.
4. **Fallback parsing** — Even with structured outputs, we keep robust parsing fallbacks for edge cases (refusals, max_tokens reached).
5. **Prior run dedup** — Optional: moderator can load `outputs/*_results.json` to avoid re-proposing features from previous runs.
6. **SSE streaming** — FastAPI server emits events at each stage so the frontend can show live progress.

## Common Gotchas

- **`python -m backend.main`** not `python backend/main.py` — needs the package import path.
- **`thinking` + `output_config`** are compatible — grammars only apply to final output, not thinking blocks.
- **DebateMessage uses `alias="from"`** — the JSON field is `"from"` but the Python attribute is `from_agent` (because `from` is a reserved keyword).
- **`max_retries=3`** on the Anthropic client handles 429/5xx automatically — don't add your own retry loop on top.
