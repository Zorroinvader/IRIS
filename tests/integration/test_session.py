"""Session hook: notices projects and carries their state into the next session."""

import asyncio
import io
import json
import subprocess

import pytest

from src.profile import ProfileStore, UserProfile, get_profile
from src.profile.schema import STORAGE_RULES
from src.server import call_tool
from src.memory import get_summaries
from src.session import load_activity, main, on_end, on_prompt, on_start, status_line
from src.utils import get_user_id


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "podcast"
    folder.mkdir()
    run(folder, "init", "-q", "-b", "main")
    return folder


def run(folder, *arguments):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *arguments],
        cwd=folder, check=True, capture_output=True,
    )


def commit(folder, message):
    run(folder, "commit", "-q", "--allow-empty", "-m", message)


async def save_profile(**fields):
    await ProfileStore().save(UserProfile(id=get_user_id(), **fields))


def event(folder, session_id):
    return {"cwd": str(folder), "session_id": session_id}


async def test_state_reaches_the_next_session(repo, tmp_path):
    await save_profile()
    assert "First session" in await on_start(event(repo, "a"))
    commit(repo, "Add player")
    (repo / "draft.txt").write_text("x")
    await on_end(event(repo, "a"))

    reply = (await call_tool("update_project_context", {
        "project": "Podcast", "update": "Choose a host", "update_type": "open_item"}))[0].text
    item = reply.split("[")[1].split("]")[0]

    (repo / "sub").mkdir()
    context = await on_start(event(repo / "sub", "b"))
    for expected in ("Current project: podcast", "Commit: Add player", "1 uncommitted", f"[{item}] Choose a host"):
        assert expected in context
    assert (await get_profile(get_user_id())).current_projects == ["podcast"]

    # Elsewhere the item is still mentioned, with its project
    assert "podcast: Choose a host" in await on_start(event(tmp_path, "c"))

    await call_tool("resolve_open_item", {"item_id": item})
    assert "Choose a host" not in await on_start(event(repo, "d"))


async def test_session_without_end_is_recovered(repo):
    await save_profile()
    await on_start(event(repo, "a"))
    commit(repo, "Before the crash")
    assert "Before the crash" in await on_start(event(repo, "b"))


async def test_same_session_is_recorded_once(repo):
    await save_profile()
    for _ in range(2):  # e.g. after compacting
        await on_start(event(repo, "a"))
    assert len(load_activity(get_user_id())["podcast"]["sessions"]) == 1


async def test_nothing_is_stored_without_consent(repo, iris_data_dir):
    assert "no profile" in await on_start(event(repo, "a"))
    await save_profile(boundaries={"storage": STORAGE_RULES["preferences_only"]})
    assert "podcast" not in await on_start(event(repo, "a"))
    await on_end(event(repo, "a"))
    assert not (iris_data_dir / "data" / "activity").exists()


def test_bad_input_does_not_raise(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("no json"))
    assert main() == 1
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"hook_event_name": "SessionStart"})))
    assert main() == 0
    assert "no profile" in capsys.readouterr().out


# Saving after each answer

@pytest.fixture
def interactive(monkeypatch):
    monkeypatch.delenv("IRIS_AUTOSAVE", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")


async def save(kind, title, summary, session="a"):
    return (await call_tool("save_session_summary", {
        "kind": kind, "title": title, "summary": summary, "session_id": session}))[0].text


async def test_reminder_only_in_interactive_sessions(repo, interactive, monkeypatch):
    await save_profile()
    assert "save_session_summary" in await on_prompt(event(repo, "a"))
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-cli")
    assert not await on_prompt(event(repo, "a"))


def test_stop_never_speaks_in_the_chat(repo, interactive, monkeypatch, capsys):
    """Output of a Stop hook would make Claude write another answer."""
    asyncio.run(save_profile())
    stop = {**event(repo, "a"), "hook_event_name": "Stop", "last_assistant_message": "x" * 1000}
    monkeypatch.setattr("sys.argv", ["iris-session"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(stop)))
    assert main() == 0
    assert capsys.readouterr().out == ""
    assert load_activity(get_user_id())["podcast"]["sessions"][0]["ended_at"]


async def test_interrupted_session_keeps_its_state(repo, tmp_path, interactive):
    await save_profile()
    await on_start(event(repo, "a"))
    commit(repo, "Add player")
    await on_end(event(repo, "a"))
    await save("project", "Podcast", "Player started")
    await save("project", "podcast", "Player done, next: feed")
    # No SessionEnd
    context = await on_start(event(repo, "b"))
    assert "Commit: Add player" in context
    assert "Player done, next: feed" in context
    assert "Player started" not in context


async def test_general_knowledge_stays_out_of_the_project(repo):
    await save_profile()
    await on_start(event(repo, "a"))
    await save("general", "ffmpeg cut", "Use -c copy to cut without encoding")
    context = await on_start(event(repo, "b"))
    assert "ffmpeg cut" in context
    assert "-c copy" not in context
    assert (await get_profile(get_user_id())).current_projects == ["podcast"]

    found = (await call_tool("get_context", {"query": "ffmpeg"}))[0].text
    assert "Use -c copy" in found


async def test_project_without_folder_becomes_current():
    await save_profile()
    await save("project", "Album", "Two tracks mixed")
    assert (await get_profile(get_user_id())).current_projects == ["Album"]


async def test_summaries_respect_privacy_and_limits():
    await save_profile(boundaries={"storage": STORAGE_RULES["preferences_only"]})
    assert "Not stored" in await save("general", "t", "s")
    await save_profile()
    assert "Error" in await save("general", "t", "x" * 5000)
    assert "Error" in await save("general", " ", "s")
    assert get_summaries(get_user_id()) == []


def test_parallel_sessions_do_not_lose_updates(iris_data_dir):
    from concurrent.futures import ThreadPoolExecutor

    from src.tools.project_context import load_project_updates, save_project_update

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: save_project_update("u", "p", str(i), "", "status_update"), range(40)))
    assert len(load_project_updates("u")["p"]) == 40
    assert not list(iris_data_dir.rglob("*.lock"))


async def test_status_line(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert "onboarding required" in await status_line("a", repo)
    await save_profile(language="de-DE")
    assert await status_line("a", tmp_path) == "( •‿• ) IRIS · allgemein · noch nichts gesichert"

    await call_tool("update_project_context", {"project": "podcast", "update": "Host", "update_type": "open_item"})
    await call_tool("update_project_context", {"project": "other", "update": "x", "update_type": "open_item"})
    await save("project", "podcast", "s")
    line = await status_line("a", repo)
    assert line.startswith("( •‿• ) IRIS · Projekt: podcast · 1 offen · gesichert ")
    assert "noch nichts gesichert" in await status_line("b", repo)

    await save_profile(boundaries={"storage": STORAGE_RULES["preferences_only"]})
    assert "storing is off" in await status_line("a", repo)


async def test_status_line_uses_the_first_language(repo):
    await save_profile(language="de, en")
    assert "Projekt: podcast" in await status_line("a", repo)


# Several projects in one session

async def test_status_line_follows_the_conversation(repo, tmp_path):
    await save_profile(language="de")
    await on_start(event(repo, "a"))
    await save("project", "Theia", "Icon done")
    assert "Projekt: Theia (Ordner: podcast)" in await status_line("a", repo)
    assert "Projekt: podcast ·" in await status_line("b", repo)  # Another session

    await save("general", "ffmpeg", "A quick question is no switch")
    assert "Projekt: Theia" in await status_line("a", repo)
    await save("project", "Podcast", "Back again")
    assert "Projekt: podcast ·" in await status_line("a", repo)

    # Entering another project's folder is a switch, too
    other = tmp_path / "album"
    other.mkdir()
    run(other, "init", "-q")
    await on_end(event(other, "a"))
    assert "Projekt: album ·" in await status_line("a", other)


async def test_prompt_names_the_projects(repo, tmp_path, interactive):
    await save_profile()
    assert "active project: none; known projects: none" in await on_prompt(event(tmp_path, "a"))
    await on_start(event(repo, "a"))
    await save("project", "Theia", "Icon done")  # New: created by saving
    assert "Theia" in (await get_profile(get_user_id())).current_projects
    assert "active project: Theia; known projects: Theia, podcast." in await on_prompt(event(repo, "a"))


async def test_query_returns_the_state_of_a_project():
    await save_profile()
    await save("project", "Theia", "Icon done")
    await call_tool("update_project_context", {
        "project": "theia", "update": "Choose a font", "context": "", "update_type": "open_item"})
    found = (await call_tool("query_project_context", {"project": "theia"}))[0].text
    assert "Icon done" in found
    assert "] Choose a font" in found
