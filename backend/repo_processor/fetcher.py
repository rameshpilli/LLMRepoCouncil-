"""
Repository fetcher: clones repos (GitHub or local), builds file trees,
and implements the tiered content fetching strategy from Section 6.

Supports:
  - GitHub URLs (https://github.com/org/repo)
  - Local paths (/path/to/repo)
  - Caching with configurable TTL
  - Private repos via GITHUB_PAT env var or config
"""

import hashlib
import json
import os
import shutil
import subprocess
import logging
from pathlib import Path
from dataclasses import dataclass, field
import re
from datetime import datetime, timedelta, timezone

from backend.config import RepoProcessorConfig

logger = logging.getLogger(__name__)


@dataclass
class FileEntry:
    """A single file in the repo tree."""
    path: str
    size_bytes: int = 0
    line_count: int = 0
    is_tier1: bool = False


@dataclass
class RepoSnapshot:
    """Result of fetching and analyzing a repository."""
    repo_id: str
    repo_name: str
    local_path: str
    file_tree: list[FileEntry] = field(default_factory=list)
    total_lines: int = 0
    tier: int = 1
    tier1_files: dict[str, str] = field(default_factory=dict)
    tier2_files: dict[str, str] = field(default_factory=dict)
    tier3_previews: dict[str, str] = field(default_factory=dict)


class RepoFetcher:
    """Fetches and structures repository content using tiered strategy."""

    def __init__(self, config: RepoProcessorConfig | None = None):
        self.config = config or RepoProcessorConfig()
        self.cache_dir = Path(self.config.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # Resolve GitHub PAT: config > env var
        self._github_pat = self.config.github_pat or os.environ.get("GITHUB_PAT")

    def fetch(self, repo_source: str) -> RepoSnapshot:
        """Main entry point. Takes a GitHub URL or local path."""
        repo_source = repo_source.strip()
        repo_name = self._extract_repo_name(repo_source)
        repo_hash = hashlib.sha256(repo_source.encode()).hexdigest()[:12]

        cached = self._check_cache(repo_hash)
        if cached:
            logger.info(f"Using cached snapshot for {repo_name}")
            return cached

        if self._is_github_url(repo_source):
            local_path = self._clone_repo(repo_source, repo_hash)
        else:
            local_path = os.path.abspath(repo_source)
            if not os.path.isdir(local_path):
                raise FileNotFoundError(f"Target repo path does not exist: {local_path}")

        snapshot = self._build_snapshot(repo_source, repo_name, local_path)
        self._fetch_tiered_content(snapshot)
        self._save_cache(repo_hash, snapshot)

        # Clean up clone if we created it
        if self._is_github_url(repo_source):
            clone_path = Path(local_path)
            if clone_path.exists() and str(clone_path).startswith(str(self.cache_dir)):
                shutil.rmtree(clone_path, ignore_errors=True)

        return snapshot

    def _is_github_url(self, source: str) -> bool:
        return source.startswith(("http://", "https://", "git@"))

    def _parse_github_url(self, url: str) -> tuple[str, str | None]:
        """Parse a GitHub URL, extracting the clone URL and optional branch.

        Handles:
          - https://github.com/org/repo
          - https://github.com/org/repo/tree/branch-name
          - https://github.com/org/repo/tree/branch/with/slashes
          - https://github.com/org/repo.git
        Returns (clone_url, branch_or_none).
        """
        # Match: github.com/org/repo/tree/branch-name
        m = re.match(r'(https?://github\.com/[^/]+/[^/]+)/tree/(.+?)/?$', url)
        if m:
            return m.group(1), m.group(2)

        # Match: github.com/org/repo (with or without .git)
        m = re.match(r'(https?://github\.com/[^/]+/[^/]+?)(?:\.git)?/?$', url)
        if m:
            return m.group(1), None

        # Fallback — return as-is
        return url, None

    def _extract_repo_name(self, source: str) -> str:
        if self._is_github_url(source):
            clone_url, _ = self._parse_github_url(source)
            parts = clone_url.rstrip("/").rstrip(".git").split("/")
            return parts[-1] if parts else "unknown"
        return Path(source).name

    def _clone_repo(self, url: str, repo_hash: str) -> str:
        """Shallow-clone a GitHub repo, with PAT auth for private repos.

        Handles GitHub branch URLs like:
          https://github.com/org/repo/tree/branch-name
        """
        clone_dir = self.cache_dir / f"clone_{repo_hash}"
        if clone_dir.exists():
            shutil.rmtree(clone_dir)
        clone_dir.mkdir(parents=True)

        # Parse out branch from /tree/branch-name URLs
        base_url, branch = self._parse_github_url(url)

        # Inject PAT into HTTPS URL for private repos — ONLY for github.com
        # to prevent credential leakage to arbitrary hosts
        clone_url = base_url
        if self._github_pat and base_url.startswith("https://github.com/"):
            clone_url = base_url.replace("https://", f"https://{self._github_pat}@", 1)

        branch_display = f" (branch: {branch})" if branch else ""
        logger.info(f"Cloning {base_url}{branch_display} (shallow)...")

        cmd = ["git", "clone", "--depth=1", "--single-branch"]
        if branch:
            cmd += ["--branch", branch]
        cmd += [clone_url, str(clone_dir)]

        try:
            subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=180,
                check=True,
            )
        except subprocess.CalledProcessError as e:
            # Scrub PAT from error messages
            stderr = e.stderr.replace(self._github_pat, "***") if self._github_pat else e.stderr
            raise RuntimeError(f"Failed to clone {base_url}: {stderr}")
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"Clone timed out after 180s for {url}")
        except FileNotFoundError:
            raise RuntimeError("git not found. Install git to clone remote repos.")

        return str(clone_dir)

    def _build_snapshot(self, repo_source: str, repo_name: str, local_path: str) -> RepoSnapshot:
        snapshot = RepoSnapshot(
            repo_id=repo_source,
            repo_name=repo_name,
            local_path=local_path,
        )

        root = Path(local_path)
        total_lines = 0

        for file_path in sorted(root.rglob("*")):
            if not file_path.is_file():
                continue

            rel_path = str(file_path.relative_to(root))
            parts = rel_path.split(os.sep)
            if any(excluded in parts for excluded in self.config.exclude_dirs):
                continue

            line_count = 0
            size = file_path.stat().st_size
            suffix = file_path.suffix.lower()

            if suffix in self.config.source_extensions or suffix in (".md", ".txt", ".toml", ".yaml", ".yml", ".json", ".cfg"):
                try:
                    line_count = sum(1 for _ in file_path.open("r", errors="ignore"))
                except Exception:
                    pass

            is_tier1 = any(
                file_path.match(pattern) or file_path.name.lower().startswith(pattern.lower().rstrip("*"))
                for pattern in self.config.tier1_patterns
            )

            entry = FileEntry(path=rel_path, size_bytes=size, line_count=line_count, is_tier1=is_tier1)
            snapshot.file_tree.append(entry)
            total_lines += line_count

        snapshot.total_lines = total_lines

        if total_lines > self.config.large_repo_threshold:
            snapshot.tier = 3
        elif total_lines > 10_000:
            snapshot.tier = 2
        else:
            snapshot.tier = 1

        logger.info(f"{repo_name}: {total_lines} lines, {len(snapshot.file_tree)} files -> Tier {snapshot.tier}")
        return snapshot

    def _fetch_tiered_content(self, snapshot: RepoSnapshot):
        root = Path(snapshot.local_path)

        for entry in snapshot.file_tree:
            file_path = root / entry.path

            if entry.is_tier1:
                content = self._read_file_safe(file_path)
                if content:
                    snapshot.tier1_files[entry.path] = content
                continue

            suffix = Path(entry.path).suffix.lower()
            if suffix not in self.config.source_extensions and suffix not in (".md", ".toml", ".yaml", ".yml", ".json"):
                continue

            if snapshot.tier <= 2:
                content = self._read_file_safe(file_path)
                if content:
                    snapshot.tier2_files[entry.path] = content
            else:
                preview = self._read_file_preview(file_path, self.config.lines_per_file_preview)
                if preview:
                    snapshot.tier3_previews[entry.path] = preview

    def _read_file_safe(self, path: Path, max_size: int = 500_000) -> str | None:
        try:
            if path.stat().st_size > max_size:
                logger.debug(f"Skipping large file: {path} ({path.stat().st_size} bytes)")
                return None
            return path.read_text(errors="ignore")
        except Exception as e:
            logger.debug(f"Could not read {path}: {e}")
            return None

    def _read_file_preview(self, path: Path, max_lines: int) -> str | None:
        try:
            lines = []
            with path.open("r", errors="ignore") as f:
                for i, line in enumerate(f):
                    if i >= max_lines:
                        break
                    lines.append(line)
            return "".join(lines) if lines else None
        except Exception:
            return None

    def _check_cache(self, repo_hash: str) -> RepoSnapshot | None:
        cache_file = self.cache_dir / f"{repo_hash}_snapshot.json"
        if not cache_file.exists():
            return None

        try:
            raw = cache_file.read_text()
            data = json.loads(raw)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Corrupted cache file {cache_file}, discarding: {e}")
            try:
                cache_file.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        try:
            cached_at = datetime.fromisoformat(data.get("_cached_at", "2000-01-01"))
        except (ValueError, TypeError):
            logger.warning(f"Invalid cache timestamp in {cache_file}, discarding")
            return None

        if datetime.now(timezone.utc) - cached_at > timedelta(hours=self.config.cache_ttl_hours):
            logger.info(f"Cache expired for {repo_hash}")
            return None

        return RepoSnapshot(
            repo_id=data["repo_id"],
            repo_name=data["repo_name"],
            local_path=data.get("local_path", ""),
            total_lines=data["total_lines"],
            tier=data["tier"],
            tier1_files=data.get("tier1_files", {}),
            tier2_files=data.get("tier2_files", {}),
            tier3_previews=data.get("tier3_previews", {}),
        )

    def _save_cache(self, repo_hash: str, snapshot: RepoSnapshot):
        cache_file = self.cache_dir / f"{repo_hash}_snapshot.json"
        data = {
            "_cached_at": datetime.now(timezone.utc).isoformat(),
            "repo_id": snapshot.repo_id,
            "repo_name": snapshot.repo_name,
            "local_path": snapshot.local_path,
            "total_lines": snapshot.total_lines,
            "tier": snapshot.tier,
            "tier1_files": snapshot.tier1_files,
            "tier2_files": snapshot.tier2_files,
            "tier3_previews": snapshot.tier3_previews,
        }
        cache_file.write_text(json.dumps(data, indent=2))
        logger.info(f"Cached snapshot for {snapshot.repo_name}")

    def deep_fetch(self, snapshot: RepoSnapshot, file_paths: list[str]) -> dict[str, str]:
        """On-demand deep fetch for specific files (Round 2 evidence)."""
        root = Path(snapshot.local_path)
        results = {}
        for rel_path in file_paths:
            content = self._read_file_safe(root / rel_path)
            if content:
                results[rel_path] = content
        return results
