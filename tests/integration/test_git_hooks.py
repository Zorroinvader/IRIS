"""Git hooks write the IRIS commit schema and refuse a push that skips it."""

import asyncio
import io
import subprocess
from pathlib import Path

import pytest

from src.git_hooks import MARKER, commit_msg, install_hooks, main, pre_push, prepare_commit_msg
from src.server import call_tool
from tests.helpers import save_profile
from tests.integration.test_session import commit, run


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "podcast"
    folder.mkdir()
    run(folder, "init", "-q", "-b", "main")
    return folder


def git_out(folder, *arguments):
    return subprocess.run(
        ["git", *arguments], cwd=folder, capture_output=True, text=True, check=True
    ).stdout


def open_item(text="Choose a host"):
    reply = asyncio.run(call_tool("update_project_context", {
        "project": "podcast", "update": text, "update_type": "open_item"}))[0].text
    return reply.split("[")[1].split("]")[0]


def hook_message(folder: Path, summary: str) -> Path:
    path = folder / "COMMIT_EDITMSG"
    path.write_text(summary + "\n", encoding="utf-8")
    return path


def prepare_profile():
    asyncio.run(save_profile())


def test_prepare_commit_msg_adds_open_todos(repo, monkeypatch):
    prepare_profile()
    open_item()
    monkeypatch.chdir(repo)
    path = hook_message(repo, "Add player")
    assert prepare_commit_msg([str(path)], repo) == 0
    assert path.read_text(encoding="utf-8") == "Add player\n\n## Choose a host\n"


def test_commit_msg_refuses_empty_summary(repo, monkeypatch, capsys):
    prepare_profile()
    monkeypatch.chdir(repo)
    path = hook_message(repo, "# Please enter the commit message")
    assert commit_msg([str(path)], repo) == 1
    assert "short summary" in capsys.readouterr().err


def test_commit_and_push_keep_the_schema(repo, tmp_path, monkeypatch):
    prepare_profile()
    open_item()
    monkeypatch.chdir(repo)
    assert install_hooks(repo)
    assert MARKER in (repo / ".git" / "hooks" / "pre-push").read_text(encoding="utf-8")
    assert git_out(repo, "config", "--get", "commit.cleanup").strip() == "whitespace"

    (repo / "player.txt").write_text("ok", encoding="utf-8")
    run(repo, "add", "player.txt")
    commit(repo, "Add player")
    message = git_out(repo, "log", "-1", "--format=%B")
    assert message.startswith("Add player")
    assert "## Choose a host" in message

    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    run(repo, "remote", "add", "origin", str(remote))
    pushed = subprocess.run(
        ["git", "push", "-u", "origin", "main"],
        cwd=repo, capture_output=True, text=True, check=False,
    )
    assert pushed.returncode == 0, pushed.stderr


def test_pre_push_refuses_commit_without_schema(repo, monkeypatch, capsys):
    prepare_profile()
    open_item()
    monkeypatch.chdir(repo)
    commit(repo, "Add player")
    sha = git_out(repo, "rev-parse", "HEAD").strip()
    monkeypatch.setattr("sys.stdin", io.StringIO(f"refs/heads/main {sha} refs/heads/main {'0'*40}\n"))
    assert pre_push(repo) == 1
    err = capsys.readouterr().err
    assert "missing open todos" in err
    assert "## Choose a host" in err


def test_hooks_leave_git_alone_without_profile(repo, monkeypatch):
    monkeypatch.chdir(repo)
    monkeypatch.setattr("sys.argv", ["iris-git", "prepare-commit-msg", str(hook_message(repo, "Add player"))])
    assert main() == 0
    assert (repo / "COMMIT_EDITMSG").read_text(encoding="utf-8") == "Add player\n"
