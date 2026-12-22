"""
Retrieval Engine
================

Local search by words (BM25), used while Gaia is not reachable. Search by meaning
happens in Gaia with local models.

Research basis:
- Wu et al. (2024): User outputs drive personalization
- Most-relevant-first ordering maximizes quality
"""

from src.retrieval.hybrid import retrieve_relevant_outputs

__all__ = ["retrieve_relevant_outputs"]
