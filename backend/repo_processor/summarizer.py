"""
Hierarchical Repo Summarizer (Section 6 of spec).

For Tier 3 (large) repos, runs a lightweight LLM pass to produce
per-module feature summaries before the main Analyst Agent runs.

Supports parallel summarization via ThreadPoolExecutor for Tier 3.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from dataclasses import dataclass, field

import anthropic

from backend.config import AppConfig, default_config
from backend.llm_gateway import get_gateway
from backend.repo_processor.fetcher import RepoSnapshot

logger = logging.getLogger(__name__)


@dataclass
class ModuleSummary:
    """Summary of a single module/directory."""
    module_path: str
    primary_capability: str  # 1-3 sentence description
    key_files: list[str] = field(default_factory=list)
    detected_patterns: list[str] = field(default_factory=list)  # decorators, base classes, imports


@dataclass
class RepoSummary:
    """Aggregated summary of an entire repository."""
    repo_name: str
    tier: int
    total_lines: int
    module_summaries: list[ModuleSummary] = field(default_factory=list)
    tier1_content: dict[str, str] = field(default_factory=dict)  # Always included


class RepoSummarizer:
    """
    Produces structured summaries from RepoSnapshots.
    For Tier 1/2 repos, passes content through directly.
    For Tier 3 repos, runs LLM-based module summarization in parallel.
    """

    def __init__(self, config: AppConfig | None = None):
        self.config = config or default_config
        self.gateway = get_gateway()
        # Cap workers — all LLM calls go through the shared gateway which enforces
        # sequential execution via semaphore, but parallel submissions queue up nicely.
        # Use config value but cap at 2 to avoid bursting the rate limit bucket.
        self.max_workers = min(self.config.repo_processor.summarizer_max_workers, 2)

    def summarize(self, snapshot: RepoSnapshot) -> RepoSummary:
        """Produce a RepoSummary from a RepoSnapshot."""
        summary = RepoSummary(
            repo_name=snapshot.repo_name,
            tier=snapshot.tier,
            total_lines=snapshot.total_lines,
            tier1_content=snapshot.tier1_files,
        )

        if snapshot.tier <= 2:
            # For small/medium repos, group files by directory and summarize
            summary.module_summaries = self._summarize_by_directory(snapshot.tier2_files)
        else:
            # For large repos, use LLM to extract feature signals from previews
            summary.module_summaries = self._llm_summarize_modules(snapshot)

        logger.info(
            f"Summarized {snapshot.repo_name}: "
            f"{len(summary.module_summaries)} modules, tier {snapshot.tier}"
        )
        return summary

    def _summarize_by_directory(self, files: dict[str, str]) -> list[ModuleSummary]:
        """Group files by top-level directory, analyze code patterns, and create rich summaries."""
        modules: dict[str, dict[str, str]] = {}

        for file_path, content in files.items():
            parts = Path(file_path).parts
            module = parts[0] if len(parts) > 1 else "root"
            modules.setdefault(module, {})[file_path] = content

        summaries = []
        for module_path, module_files in sorted(modules.items()):
            patterns = self._detect_code_patterns(module_files)
            capability = self._infer_capability_from_code(module_path, module_files, patterns)
            summaries.append(ModuleSummary(
                module_path=module_path,
                primary_capability=capability,
                key_files=list(module_files.keys())[:10],
                detected_patterns=patterns,
            ))

        return summaries

    def _detect_code_patterns(self, files: dict[str, str]) -> list[str]:
        """Analyze source code to detect architectural patterns, frameworks, and features."""
        patterns = set()
        import_set = set()

        for file_path, content in files.items():
            suffix = Path(file_path).suffix.lower()
            if suffix not in ('.py', '.js', '.ts', '.jsx', '.tsx', '.java', '.go', '.rs'):
                continue

            lines = content.split('\n')[:200]  # analyze first 200 lines
            for line in lines:
                stripped = line.strip()

                # Python patterns
                if suffix == '.py':
                    if stripped.startswith('from ') or stripped.startswith('import '):
                        pkg = stripped.split()[1].split('.')[0]
                        import_set.add(pkg)
                    if stripped.startswith('@app.') or stripped.startswith('@router.'):
                        patterns.add('REST API endpoints')
                    if 'async def' in stripped:
                        patterns.add('async/await pattern')
                    if stripped.startswith('class ') and '(BaseModel)' in stripped:
                        patterns.add('Pydantic models')
                    if stripped.startswith('class ') and ('TestCase)' in stripped or stripped.startswith('class Test')):
                        patterns.add('unit tests')
                    if '@celery' in stripped or '@task' in stripped:
                        patterns.add('background tasks (Celery)')
                    if 'websocket' in stripped.lower():
                        patterns.add('WebSocket support')
                    if 'grpc' in stripped.lower():
                        patterns.add('gRPC services')
                    if stripped.startswith('@login_required') or 'authenticate' in stripped.lower():
                        patterns.add('authentication')
                    if 'cache' in stripped.lower() and ('redis' in stripped.lower() or 'cache' in stripped.lower()):
                        patterns.add('caching layer')
                    if 'logging' in stripped or 'logger' in stripped:
                        patterns.add('structured logging')
                    if 'retry' in stripped.lower() or 'backoff' in stripped.lower():
                        patterns.add('retry/backoff logic')
                    if 'stream' in stripped.lower() and ('yield' in stripped or 'SSE' in stripped):
                        patterns.add('streaming responses')

                # JS/TS patterns
                if suffix in ('.js', '.ts', '.jsx', '.tsx'):
                    if 'import ' in stripped:
                        parts = stripped.split('from ')
                        if len(parts) > 1:
                            pkg = parts[1].strip().strip("'\"").split('/')[0]
                            import_set.add(pkg)
                    if 'useState' in stripped or 'useEffect' in stripped:
                        patterns.add('React hooks')
                    if 'express()' in stripped or 'app.get(' in stripped or 'app.post(' in stripped:
                        patterns.add('Express.js routes')
                    if 'middleware' in stripped.lower():
                        patterns.add('middleware pattern')

        # Infer features from imports
        import_signals = {
            'fastapi': 'FastAPI framework', 'flask': 'Flask framework', 'django': 'Django framework',
            'sqlalchemy': 'SQL ORM (SQLAlchemy)', 'prisma': 'Prisma ORM',
            'redis': 'Redis integration', 'celery': 'task queue (Celery)',
            'pytest': 'pytest test suite', 'unittest': 'unit test suite',
            'prometheus_client': 'Prometheus metrics', 'opentelemetry': 'OpenTelemetry tracing',
            'sentry_sdk': 'Sentry error tracking', 'boto3': 'AWS SDK integration',
            'docker': 'Docker SDK', 'kubernetes': 'Kubernetes client',
            'jwt': 'JWT authentication', 'oauth': 'OAuth integration',
            'graphql': 'GraphQL API', 'strawberry': 'GraphQL (Strawberry)',
            'pydantic': 'Pydantic validation', 'marshmallow': 'Marshmallow serialization',
            'alembic': 'database migrations', 'tensorflow': 'TensorFlow ML',
            'torch': 'PyTorch ML', 'anthropic': 'Anthropic API', 'openai': 'OpenAI API',
            'langchain': 'LangChain framework', 'react': 'React UI',
            'next': 'Next.js framework', 'socket': 'WebSocket support',
        }
        for pkg, signal in import_signals.items():
            if pkg in import_set:
                patterns.add(signal)

        return sorted(patterns)

    def _infer_capability_from_code(self, module_path: str, files: dict[str, str], patterns: list[str]) -> str:
        """Build a descriptive capability string from detected patterns and file contents."""
        if not patterns:
            return f"Module with {len(files)} files"

        # Identify key files (entry points, configs, main modules)
        key_indicators = []
        for fp in files:
            name = Path(fp).name.lower()
            if name in ('main.py', 'app.py', 'server.py', 'index.js', 'index.ts'):
                key_indicators.append(f"entry point: {fp}")
            elif name in ('routes.py', 'urls.py', 'router.py', 'api.py'):
                key_indicators.append(f"API routing: {fp}")
            elif name.startswith('test_') or name.endswith('_test.py'):
                key_indicators.append(f"tests: {fp}")
            elif 'model' in name or 'schema' in name:
                key_indicators.append(f"data models: {fp}")
            elif 'config' in name or 'settings' in name:
                key_indicators.append(f"configuration: {fp}")

        pattern_str = ", ".join(patterns[:6])
        capability = f"Provides: {pattern_str}."
        if key_indicators:
            capability += f" Key structure: {'; '.join(key_indicators[:3])}."
        return capability

    def _llm_summarize_modules(self, snapshot: RepoSnapshot) -> list[ModuleSummary]:
        """
        For Tier 3 repos: group file previews by directory, then ask
        a lightweight model to extract the primary capability per module.

        Uses ThreadPoolExecutor for parallel summarization.
        """
        # Group previews by top-level directory
        modules: dict[str, dict[str, str]] = {}
        for file_path, preview in snapshot.tier3_previews.items():
            parts = Path(file_path).parts
            module = parts[0] if len(parts) > 1 else "root"
            modules.setdefault(module, {})[file_path] = preview

        if not modules:
            return []

        logger.info(
            f"Summarizing {len(modules)} modules in parallel "
            f"(max_workers={self.max_workers})"
        )

        summaries: list[ModuleSummary] = []

        def _summarize_one(module_path: str, files: dict[str, str]) -> ModuleSummary:
            """Summarize a single module via LLM call."""
            file_listing = "\n".join(
                f"--- {fp} ---\n{content[:500]}"
                for fp, content in list(files.items())[:15]  # Cap files per module
            )

            prompt = (
                f"You are analyzing module '{module_path}' from a software repository.\n"
                f"Below are the first ~50 lines of each file in this module.\n\n"
                f"{file_listing}\n\n"
                f"Provide a concise analysis in this format:\n"
                f"CAPABILITY: 1-2 sentences on what this module does for end users or developers.\n"
                f"PATTERNS: List key architectural patterns (e.g., REST endpoints, async handlers, pub/sub, caching, auth middleware).\n"
                f"FEATURES: List specific user-facing features this code implements (e.g., 'rate limiting on API routes', 'JWT-based auth with refresh tokens').\n"
                f"Be specific about WHAT the code does, not generic descriptions."
            )

            try:
                response = self.gateway.call(
                    model=self.config.models.summarizer_model,
                    max_tokens=200,
                    messages=[{"role": "user", "content": prompt}],
                )
                capability = response.content[0].text.strip()
            except Exception as e:
                logger.warning(f"LLM summarization failed for {module_path}: {e}")
                capability = f"Module with {len(files)} files (summarization failed)"

            return ModuleSummary(
                module_path=module_path,
                primary_capability=capability,
                key_files=list(files.keys())[:10],
            )

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(_summarize_one, mod_path, mod_files): mod_path
                for mod_path, mod_files in sorted(modules.items())
            }

            for future in as_completed(futures):
                mod_path = futures[future]
                try:
                    summary = future.result()
                    summaries.append(summary)
                except Exception as e:
                    logger.error(f"Module summarization crashed for {mod_path}: {e}")
                    summaries.append(ModuleSummary(
                        module_path=mod_path,
                        primary_capability=f"Summarization failed: {e}",
                        key_files=[],
                    ))

        # Sort by module path for deterministic output
        summaries.sort(key=lambda s: s.module_path)
        return summaries
