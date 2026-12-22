"""
Local Retrieval
===============

Past outputs on this device, found by words (BM25). Used only while Gaia is not
reachable: Gaia searches the memory of all devices by meaning with local models,
so IRIS itself needs no embedding service and no API key.

Research basis:
- Wu et al. (2024): Most-relevant-first ordering maximizes quality
"""

from uuid import UUID

from src.retrieval.bm25_search import search_bm25
from src.storage.file_store import get_output_store


# ═══════════════════════════════════════════════════════════
# RETRIEVAL
# ═══════════════════════════════════════════════════════════

async def retrieve_relevant_outputs(user_id: UUID, query: str, top_k: int = 5) -> list[tuple[dict, float]]:
    """
    The past outputs that share the most words with the query.

    Returns:
        (output, score) pairs, the best first; the score is relative to the best (1.0),
        outputs without a shared word are left out
    """
    outputs = await get_output_store().list_all(user_id)
    if not outputs:
        return []
    results = await search_bm25(user_id=user_id, outputs=outputs, query=query, top_k=top_k)
    best = max((score for _, score in results), default=0)
    if best <= 0:
        return []
    by_id = {output["id"]: output for output in outputs}
    return [(by_id[output_id], score / best) for output_id, score in results if score > 0 and output_id in by_id]


# ═══════════════════════════════════════════════════════════
# FORMATTING FOR LLM
# ═══════════════════════════════════════════════════════════

def format_outputs_for_llm(results: list[tuple[dict, float]]) -> str:
    """
    Format retrieved outputs as markdown for LLM.

    Args:
        results: List of (output_dict, score) tuples

    Returns:
        Markdown-formatted string

    Example output:
        ## Relevant Past Outputs

        ### 1. team status update (relevance: 85%)
        Hi team,

        Quick update:
        • Segment 2 complete
        ...

        ---

        ### 2. meeting notes (relevance: 72%)
        ...
    """
    if not results:
        return "*(No relevant past outputs found)*"

    lines = []

    for idx, (output, score) in enumerate(results, start=1):
        context = output.get("context", "output")
        content = output["content"]
        created_at = output.get("created_at", "")

        # Format score as percentage
        relevance = int(score * 100)

        lines.append(f"### {idx}. {context} (relevance: {relevance}%)")
        lines.append(f"*Created: {created_at}*")
        lines.append("")
        lines.append(content.strip())
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)
