"""
Session Summaries
=================

What was worked out in a session, in a few sentences. Two kinds:
- project: the state of a project, shown at the start of its next session
- general: answers and solutions without a project, found again by search

Each session keeps one summary per project or topic and replaces it as the
work goes on, so an interrupted session loses at most its last answer.

Storage: one file per summary, so parallel sessions never overwrite each other.
"""

import hashlib
import json
from pathlib import Path
from typing import Optional
from uuid import UUID

from src.utils import get_iris_root, utc_now, write_atomic

KINDS = ("project", "general")


def get_summaries_path(user_id: UUID) -> Path:
    """Folder with the user's summaries."""
    folder = get_iris_root() / "data" / "memory" / "summaries" / str(user_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def save_summary(user_id: UUID, session_id: str, kind: str, title: str, summary: str) -> dict:
    """
    Save the summary of a session, replacing its earlier one with this title.

    Args:
        title: Project name or topic
    """
    return store_summary(user_id, {
        "session_id": session_id,
        "kind": kind,
        "title": title,
        "summary": summary,
        "updated_at": utc_now().isoformat(),
    })


def store_summary(user_id: UUID, entry: dict) -> dict:
    """Write a complete entry, also one from another computer."""
    key = "\n".join((entry["session_id"], entry["kind"], entry["title"].lower()))
    path = get_summaries_path(user_id) / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"
    write_atomic(path, json.dumps(entry, indent=2, ensure_ascii=False))
    return entry


def get_summaries(
    user_id: UUID,
    kind: Optional[str] = None,
    title: Optional[str] = None,
    limit: Optional[int] = None,
) -> list[dict]:
    """Summaries, newest first."""
    found = []
    for path in get_summaries_path(user_id).glob("*.json"):
        try:
            found.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue  # One damaged file must not hide the others
    found = [
        s for s in found
        if kind in (None, s["kind"]) and (title is None or s["title"].lower() == title.lower())
    ]
    found.sort(key=lambda s: s["updated_at"], reverse=True)
    return found[:limit]


def search_summaries(user_id: UUID, query: str, limit: int = 5) -> list[dict]:
    """Summaries that match the query, best first."""
    from src.retrieval.bm25_search import BM25Index

    summaries = get_summaries(user_id)
    index = BM25Index()
    index.build([
        {"id": str(i), "context": s["title"], "content": s["summary"]}
        for i, s in enumerate(summaries)
    ])
    return [summaries[int(i)] for i, _ in index.search(query, top_k=limit)]


def format_summaries_for_llm(summaries: list[dict]) -> str:
    """Markdown list of summaries."""
    if not summaries:
        return "*(Nothing found)*"
    return "\n\n".join(
        f"### {s['title']} ({s['kind']}, {s['updated_at'][:10]})\n{s['summary']}" for s in summaries
    )
