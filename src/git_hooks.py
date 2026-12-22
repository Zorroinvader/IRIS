"""
Git Hooks
=========

`iris-git`: IRIS steps in when a project is committed or pushed.

  iris-git install                 put the hooks into the current repository
  iris-git prepare-commit-msg FILE write the schema into the message
  iris-git commit-msg FILE         fill missing todos, refuse a message without a summary
  iris-git pre-push                refuse a push whose tip commit does not follow the schema

The schema is a short summary of the change, then the project's open todos,
each line starting with ##. Without a profile, or if storing work context is
forbidden, the hooks leave git alone.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

from src.commit_schema import apply_schema, format_message, parse_message, validate_message
from src.profile import UserProfile, allows_content_storage
from src.profile.store import get_default_data_dir
from src.session import detect_project, git
from src.tools.project_context import get_open_items
from src.utils import get_user_id

MARKER = "# IRIS commit schema"
HOOKS = ("prepare-commit-msg", "commit-msg", "pre-push")
PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def hook_script(name: str) -> str:
    """Shell hook that calls this module with the same Python that installed it."""
    python = sys.executable.replace("\\", "/")
    root = str(PACKAGE_ROOT).replace("\\", "/")
    return (
        "#!/bin/sh\n"
        f"{MARKER}\n"
        f"export PYTHONPATH=\"{root}{os.pathsep}${{PYTHONPATH}}\"\n"
        f"exec \"{python}\" -m src.git_hooks {name} \"$@\"\n"
    )


def hooks_dir(root: Path) -> Path | None:
    """The repository's hooks folder, or None if this is not a git repo."""
    path = git(root, "rev-parse", "--git-path", "hooks")
    if not path:
        return None
    folder = Path(path)
    return folder if folder.is_absolute() else (root / folder)


def install_hooks(root: Path) -> bool:
    """
    Install IRIS hooks in a repository.

    Existing foreign hooks stay untouched. Returns True if IRIS hooks are in place.
    """
    folder = hooks_dir(root)
    if folder is None:
        return False
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name in HOOKS:
            path = folder / name
            if path.exists() and MARKER not in path.read_text(encoding="utf-8", errors="replace"):
                return False
            path.write_text(hook_script(name), encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        current = git(root, "config", "--get", "commit.cleanup")
        if current in ("", "strip", "default"):
            subprocess.run(
                ["git", "config", "commit.cleanup", "whitespace"],
                cwd=root,
                capture_output=True,
                check=False,
            )
    except OSError:
        return False
    return True


def storage_ready() -> bool:
    """Whether IRIS may read project todos for commit messages."""
    path = get_default_data_dir() / f"{get_user_id()}.json"
    try:
        profile = UserProfile.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return allows_content_storage(profile)


def project_todos(cwd: Path) -> list[str]:
    """Open items of the project in this folder, oldest first."""
    detected = detect_project(cwd)
    if not detected:
        return []
    name, root = detected
    keys = {name.lower(), root.name.lower()}
    return [
        item["update"]
        for item in get_open_items(get_user_id())
        if item["project"].lower() in keys
    ]


def read_message(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_message(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def apply_to_file(path: Path, cwd: Path) -> str:
    """Write the schema into a commit-message file and return the new text."""
    text = apply_schema(read_message(path), project_todos(cwd))
    write_message(path, text)
    return text


def fail(reason: str, example: str) -> int:
    """Tell git to stop, and show the schema the user still needs."""
    print(f"IRIS: {reason}", file=sys.stderr)
    print("Expected commit message:", file=sys.stderr)
    print(example, file=sys.stderr, end="" if example.endswith("\n") else "\n")
    print("Amend the commit, then push again.", file=sys.stderr)
    return 1


def prepare_commit_msg(arguments: list[str], cwd: Path) -> int:
    """Fill the todo list before the user or editor sees the message."""
    if not arguments:
        return 0
    apply_to_file(Path(arguments[0]), cwd)
    return 0


def commit_msg(arguments: list[str], cwd: Path) -> int:
    """Keep the schema, and refuse a commit that has nothing to say."""
    if not arguments:
        return 0
    path = Path(arguments[0])
    text = apply_to_file(path, cwd)
    todos = project_todos(cwd)
    reason = validate_message(text, todos)
    if reason:
        summary, _, trailers = parse_message(text)
        example = format_message(summary or "Short summary of what changed", todos, trailers)
        return fail(reason, example)
    return 0


def commits_to_check(local_sha: str) -> list[str]:
    """The tip commit of a ref that is about to be pushed."""
    if not local_sha or set(local_sha) <= {"0"}:
        return []
    return [local_sha]


def pre_push(cwd: Path) -> int:
    """Refuse a push if the commit being published does not follow the schema."""
    todos = project_todos(cwd)
    for line in sys.stdin.read().splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        local_sha = parts[1]
        for sha in commits_to_check(local_sha):
            message = git(cwd, "log", "-1", "--format=%B", sha)
            reason = validate_message(message, todos)
            if reason:
                summary, _, trailers = parse_message(message)
                example = format_message(summary or "Short summary of what changed", todos, trailers)
                return fail(reason, example)
    return 0


def main() -> int:
    """Entry point for iris-git and for the installed hook scripts."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    arguments = sys.argv[1:]
    command = arguments[0] if arguments else ""
    cwd = Path.cwd()

    if command == "install":
        detected = detect_project(cwd)
        if not detected:
            print("IRIS: not a git project.", file=sys.stderr)
            return 1
        if not storage_ready():
            print("IRIS: hooks stay off until a profile allows storing work context.", file=sys.stderr)
            return 1
        if not install_hooks(detected[1]):
            print("IRIS: could not install git hooks (another hook is already there?).", file=sys.stderr)
            return 1
        print("IRIS: commit schema hooks installed.")
        return 0

    if command not in HOOKS:
        print("Usage: iris-git install|prepare-commit-msg|commit-msg|pre-push", file=sys.stderr)
        return 1

    if not storage_ready():
        return 0

    detected = detect_project(cwd)
    if detected:
        install_hooks(detected[1])

    rest = arguments[1:]
    if command == "prepare-commit-msg":
        return prepare_commit_msg(rest, cwd)
    if command == "commit-msg":
        return commit_msg(rest, cwd)
    return pre_push(cwd)


if __name__ == "__main__":
    sys.exit(main())
