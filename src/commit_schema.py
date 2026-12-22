"""
Commit Message Schema
=====================

A commit that leaves a project carries two things:
1. A short summary of what changed
2. The open todos of that project, each line starting with ##

Git treats lines starting with # as comments. ## is still a comment line
unless commit.cleanup is whitespace (or the commit uses -m, which already
keeps those lines). The git hooks set that cleanup so the todos survive.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

TRAILER = re.compile(r"^[A-Za-z0-9-]+: .+")
TODO = re.compile(r"^##\s*(.*\S)\s*$")


def is_comment(line: str) -> bool:
    """Git comment: starts with #, but ## is a todo, not a comment."""
    return line.startswith("#") and not line.startswith("##")


def is_trailer(line: str) -> bool:
    """A git trailer such as Co-authored-by or Signed-off-by."""
    return bool(TRAILER.match(line))


def todo_text(line: str) -> str | None:
    """The text of a ## todo line, or None if the line is something else."""
    match = TODO.match(line)
    return match.group(1) if match else None


def parse_message(text: str) -> tuple[str, list[str], list[str]]:
    """
    Split a commit message into summary, todos and trailers.

    Comments and blank lines are dropped. The summary is everything that is
    neither a todo nor a trailer, with surrounding whitespace removed. The
    first line is never a trailer: "docs: ..." is a subject.
    """
    summary: list[str] = []
    todos: list[str] = []
    trailers: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or is_comment(line):
            continue
        todo = todo_text(line)
        if todo is not None:
            todos.append(todo)
        elif summary and is_trailer(line):
            trailers.append(line)
        else:
            summary.append(line)
    return "\n".join(summary).strip(), todos, trailers


def format_todo(text: str) -> str:
    """One open todo as a commit-message line."""
    cleaned = " ".join(text.split())
    return f"## {cleaned}" if cleaned else ""


def format_message(summary: str, todos: Iterable[str], trailers: Iterable[str] = ()) -> str:
    """Build a commit message in the IRIS schema."""
    lines = [summary.strip()]
    todo_lines = [format_todo(item) for item in todos]
    todo_lines = [line for line in todo_lines if line]
    if todo_lines:
        lines += ["", *todo_lines]
    trailer_lines = [line for line in trailers if line]
    if trailer_lines:
        lines += ["", *trailer_lines]
    return "\n".join(lines).rstrip() + "\n"


def apply_schema(text: str, todos: Iterable[str]) -> str:
    """Keep the summary and trailers, replace the todo list with the current one."""
    summary, _, trailers = parse_message(text)
    return format_message(summary, todos, trailers)


def validate_message(text: str, todos: Iterable[str] | None = None) -> str | None:
    """
    Why the message does not follow the schema, or None if it does.

    If todos is given, every current open item must appear as a ## line.
    """
    summary, found, _ = parse_message(text)
    if not summary:
        return "Commit message needs a short summary of what changed."

    body_lines = []
    seen_todo = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or is_comment(line) or (body_lines and is_trailer(line)):
            continue
        if todo_text(line) is not None:
            seen_todo = True
            body_lines.append(line)
            continue
        if seen_todo:
            return "After the ## todos the message may only contain further ## lines."
        body_lines.append(line)

    if todos is None:
        return None

    expected = [" ".join(item.split()) for item in todos if " ".join(item.split())]
    missing = [item for item in expected if item not in found]
    if missing:
        return "Commit message is missing open todos: " + "; ".join(missing)
    return None
