"""
BM25 Keyword Search
===================

BM25 (Best Matching 25) algorithm for keyword-based retrieval.

Why BM25:
- Industry standard for keyword search (used by Elasticsearch, Lucene)
- Better than TF-IDF for short documents
- Handles document length normalization
- Fast: O(n) search over indexed documents

Research basis:
- Robertson & Zaragoza (2009): "The Probabilistic Relevance Framework: BM25 and Beyond"
- Used in hybrid retrieval systems (BM25 + vector) for best of both worlds
"""

import math
import re
from typing import Optional
from uuid import UUID

import numpy as np
from rank_bm25 import BM25Okapi


# ═══════════════════════════════════════════════════════════
# BM25 INDEX
# ═══════════════════════════════════════════════════════════

class _BM25(BM25Okapi):
    """
    BM25 with the non-negative IDF used by Lucene.

    The original IDF is zero or negative for terms in half of the documents
    or more, so a user with one or two stored outputs never got a match.
    """

    def _calc_idf(self, nd):
        for word, freq in nd.items():
            self.idf[word] = math.log(1 + (self.corpus_size - freq + 0.5) / (freq + 0.5))


class BM25Index:
    """
    BM25 keyword search index for user outputs.

    Builds an in-memory BM25 index from outputs.
    Fast enough for <10,000 documents (single-user use case).
    """

    def __init__(self):
        """Initialize empty BM25 index."""
        self.bm25: Optional[BM25Okapi] = None
        self.output_ids: list[str] = []
        self.outputs: list[dict] = []

    def build(self, outputs: list[dict]) -> None:
        """
        Build BM25 index from outputs.

        Args:
            outputs: List of output dicts with 'id' and 'content' fields

        Example:
            outputs = [
                {"id": "001", "content": "Quick team update..."},
                {"id": "002", "content": "Meeting notes..."},
            ]
        """
        if not outputs:
            self.bm25 = None
            self.output_ids = []
            self.outputs = []
            return

        # Store outputs
        self.outputs = outputs
        self.output_ids = [o["id"] for o in outputs]

        # The context ("team status email") describes the output: index it too
        tokenized_docs = [
            self._tokenize(f"{output.get('context') or ''} {output['content']}")
            for output in outputs
        ]

        # Build BM25 index
        self.bm25 = _BM25(tokenized_docs)

    def search(self, query: str, top_k: int = 5) -> list[tuple[str, float]]:
        """
        Search for most relevant documents.

        Args:
            query: Search query
            top_k: Number of results to return

        Returns:
            List of (output_id, bm25_score) tuples, sorted by score (highest first)

        Example:
            results = index.search("team status update", top_k=3)
            # [("001", 5.23), ("005", 3.45), ("012", 2.11)]
        """
        if self.bm25 is None or not self.outputs:
            return []

        # Tokenize query
        query_tokens = self._tokenize(query)

        # Get BM25 scores for all documents
        scores = self.bm25.get_scores(query_tokens)

        # Get top-K indices
        top_indices = np.argsort(scores)[-top_k:][::-1]  # Highest first

        # Return (output_id, score) pairs
        return [
            (self.output_ids[idx], float(scores[idx]))
            for idx in top_indices
            if scores[idx] > 0  # Filter out zero scores
        ]

    def _tokenize(self, text: str) -> list[str]:
        """
        Tokenize text for BM25.

        Lowercase words without punctuation.
        Production: use proper tokenizer (nltk, spaCy).

        Args:
            text: Text to tokenize

        Returns:
            List of tokens
        """
        return re.findall(r"\w+", text.lower())


# ═══════════════════════════════════════════════════════════
# CACHED SEARCH
# ═══════════════════════════════════════════════════════════

_indices: dict[UUID, BM25Index] = {}


def invalidate_bm25(user_id: UUID) -> None:
    """Invalidate cached index when outputs change."""
    _indices.pop(user_id, None)


async def search_bm25(
    user_id: UUID,
    outputs: list[dict],
    query: str,
    top_k: int = 5
) -> list[tuple[str, float]]:
    """
    Search user's outputs with BM25.

    Caches indices per user for performance.

    Args:
        user_id: User UUID
        outputs: User's outputs
        query: Search query
        top_k: Number of results

    Returns:
        List of (output_id, score) tuples
    """
    # Get or build index. Other sessions change the outputs too, so compare them
    cached = _indices.get(user_id)
    if cached is None or cached.output_ids != [o["id"] for o in outputs]:
        index = BM25Index()
        index.build(outputs)
        _indices[user_id] = index

    return _indices[user_id].search(query, top_k=top_k)
