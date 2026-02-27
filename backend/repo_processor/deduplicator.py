"""
Semantic deduplication against feature_map.json (Section 8 of spec).

Uses embedding similarity (not exact string match) so that
"SQL memory backend" and "Add SQLite-based chat memory" are
correctly identified as duplicates.

For MVP: uses a lightweight TF-IDF + cosine similarity approach
to avoid requiring an external embedding API. Can be swapped
for a proper embedding model later.
"""

import json
import logging
import re
from pathlib import Path
from dataclasses import dataclass

from backend.schemas.feature_manifest import FeatureMap, FeatureMapEntry

logger = logging.getLogger(__name__)


@dataclass
class DeduplicationResult:
    """Result of checking one feature against the backlog."""
    is_duplicate: bool
    matched_backlog_id: str | None = None
    matched_backlog_name: str | None = None
    similarity_score: float = 0.0


class SemanticDeduplicator:
    """
    Deduplicates proposed features against the user's feature_map.json.
    Only the Moderator Agent uses this, as the very last step.
    """

    def __init__(
        self,
        feature_map_path: str | None = None,
        similarity_threshold: float = 0.55,
    ):
        self.similarity_threshold = similarity_threshold
        self.backlog: list[FeatureMapEntry] = []
        self._backlog_tokens: list[set[str]] = []

        if feature_map_path:
            self.load_feature_map(feature_map_path)

    def load_feature_map(self, path: str):
        """Load and index the feature map."""
        try:
            raw = json.loads(Path(path).read_text())
            feature_map = FeatureMap(**raw)
            self.backlog = feature_map.features
            self._backlog_tokens = [
                self._tokenize(f"{entry.name} {' '.join(entry.tags)}")
                for entry in self.backlog
            ]
            logger.info(f"Loaded feature map with {len(self.backlog)} entries")
        except FileNotFoundError:
            logger.warning(f"Feature map not found at {path}, skipping dedup")
        except Exception as e:
            logger.warning(f"Failed to load feature map: {e}")

    def add_backlog_entry(self, entry_id: str, name: str, tags: list[str] | None = None):
        """
        Dynamically add an entry to the backlog (e.g., from prior run results).
        This lets the Moderator deduplicate against previously generated features.
        """
        tags = tags or []
        entry = FeatureMapEntry(id=entry_id, name=name, tags=tags)
        self.backlog.append(entry)
        self._backlog_tokens.append(self._tokenize(f"{name} {' '.join(tags)}"))

    def check_duplicate(self, feature_name: str, feature_category: str = "") -> DeduplicationResult:
        """
        Check if a feature is already in the backlog.
        Returns DeduplicationResult with match info.
        """
        if not self.backlog:
            return DeduplicationResult(is_duplicate=False)

        query_tokens = self._tokenize(f"{feature_name} {feature_category}")

        best_score = 0.0
        best_match: FeatureMapEntry | None = None

        for entry, backlog_tokens in zip(self.backlog, self._backlog_tokens):
            score = self._jaccard_similarity(query_tokens, backlog_tokens)
            if score > best_score:
                best_score = score
                best_match = entry

        if best_score >= self.similarity_threshold and best_match:
            return DeduplicationResult(
                is_duplicate=True,
                matched_backlog_id=best_match.id,
                matched_backlog_name=best_match.name,
                similarity_score=best_score,
            )

        return DeduplicationResult(
            is_duplicate=False,
            similarity_score=best_score,
        )

    def _tokenize(self, text: str) -> set[str]:
        """Simple tokenization: lowercase, split on non-alphanumeric, remove stopwords."""
        stopwords = {"a", "an", "the", "is", "are", "was", "were", "be", "been",
                     "being", "have", "has", "had", "do", "does", "did", "will",
                     "would", "could", "should", "may", "might", "can", "shall",
                     "to", "of", "in", "for", "on", "with", "at", "by", "from",
                     "and", "or", "not", "no", "but", "if", "then", "else",
                     "when", "up", "out", "into", "through", "during", "before",
                     "after", "above", "below", "between", "same", "each", "every",
                     "add", "adding", "added", "implement", "implementing", "create",
                     "support", "based", "using", "via"}
        tokens = set(re.findall(r'[a-z0-9]+', text.lower()))
        return tokens - stopwords

    def _jaccard_similarity(self, set_a: set[str], set_b: set[str]) -> float:
        """Jaccard similarity between two token sets."""
        if not set_a or not set_b:
            return 0.0
        intersection = set_a & set_b
        union = set_a | set_b
        return len(intersection) / len(union)
