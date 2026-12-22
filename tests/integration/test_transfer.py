"""Moving everything IRIS knows to another computer."""

import json
import shutil
import stat
import sys

import pytest

import src.profile_cli
from src.memory.habits import load_habits
from src.memory.summaries import get_summaries
from src.profile import ProfileStore, UserProfile, get_profile
from src.profile.schema import STORAGE_RULES
from src.server import call_tool
from src.session import load_activity, on_start
from src.storage.file_store import get_output_store
from src.tools.project_context import get_open_items
from src.transfer import move_path
from src.utils import get_user_id

USER = get_user_id()


@pytest.fixture(autouse=True)
def neutral_folder(tmp_path, monkeypatch):
    """An import also starts a session in the current folder: here, none of a project."""
    folder = tmp_path / "neutral"
    folder.mkdir()
    monkeypatch.chdir(folder)


async def iris(*arguments):
    """Run the command inside the test's event loop."""
    parser_input = ["iris-profile", *map(str, arguments)]
    caught = {}

    def run(coroutine):
        caught["coroutine"] = coroutine
        return ""

    original, argv = src.profile_cli.asyncio.run, sys.argv
    src.profile_cli.asyncio.run, sys.argv = run, parser_input
    try:
        src.profile_cli.main()
    finally:
        src.profile_cli.asyncio.run, sys.argv = original, argv
    return await caught["coroutine"]


@pytest.fixture
def new_computer(iris_data_dir, monkeypatch):
    """Empties IRIS as if it were another computer."""
    def switch():
        shutil.rmtree(iris_data_dir)
        iris_data_dir.mkdir()
        for path in ("data/profiles", "outputs"):
            (iris_data_dir / path).mkdir(parents=True)
    return switch


async def fill(tmp_path, suffix=""):
    """A computer in use."""
    if not await get_profile(USER):
        await ProfileStore().save(UserProfile(id=USER, language="de-DE", boundaries={"x": "Grüße"}))
    folder = tmp_path / f"podcast{suffix}"
    folder.mkdir()
    (folder / "README.md").write_text("x")
    await on_start({"cwd": str(folder), "session_id": f"s{suffix}"})
    for name, arguments in (
        ("save_session_summary", {"kind": "project", "title": f"podcast{suffix}", "summary": f"Player{suffix}"}),
        ("save_session_summary", {"kind": "general", "title": f"ffmpeg{suffix}", "summary": "Use -c copy"}),
        ("update_project_context", {"project": f"podcast{suffix}", "update": f"Host{suffix}", "context": "",
                                    "update_type": "open_item"}),
        ("record_observations", {"observations": [{
            "action": "new", "aspect": "wants_to_see", "text": f"Sources{suffix}", "explicit": True}]}),
        ("apply_feedback_change", {"category": "proactivity", "change_type": "more_proactive",
                                   "user_feedback": f"f{suffix}", "reasoning": "r"}),
        ("log_output", {"content": f"Text{suffix}", "context": "mail"}),
    ):
        await call_tool(name, {**arguments, "session_id": f"s{suffix}"})


def snapshot(root):
    """All stored data, without what a new session adds by itself."""
    return {
        str(p.relative_to(root)): json.loads(p.read_text(encoding="utf-8")) for p in root.rglob("*.json")
        if "backups" not in p.parts and "profiles" not in p.parts
    }


async def test_everything_arrives(tmp_path, iris_data_dir, new_computer):
    await fill(tmp_path)
    before = snapshot(iris_data_dir)
    target = tmp_path / "context.json"
    assert "1 projects, 1 open items, 2 summaries, 1 learned habits, 1 stored texts" in await iris(
        "export", "--all", target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600

    new_computer()
    text = await iris("import", target)
    for expected in ("Grüße", "Sources", "Host", "podcast", "ffmpeg"):
        assert expected in text
    assert snapshot(iris_data_dir) == before


async def test_two_computers_are_merged(tmp_path, iris_data_dir, new_computer):
    await fill(tmp_path)
    target = tmp_path / "context.json"
    await iris("export", "--all", target)
    new_computer()
    await fill(tmp_path, "2")
    before = snapshot(iris_data_dir)

    with pytest.raises(src.profile_cli.ProfileError, match="--keep"):
        await iris("import", target)
    assert snapshot(iris_data_dir) == before

    await iris("import", target, "--keep")
    assert set(load_activity(USER)) == {"podcast", "podcast2"}
    assert {i["update"] for i in get_open_items(USER)} == {"Host", "Host2"}
    assert len(get_summaries(USER)) == 4
    assert {h.text for h in load_habits(USER)} == {"Sources", "Sources2"}
    outputs = await get_output_store().list_all(USER)
    assert [(o["id"], o["content"]) for o in outputs] == [("001", "Text2"), ("002", "Text")]

    merged = snapshot(iris_data_dir)
    await iris("import", target, "--keep")
    assert snapshot(iris_data_dir) == merged
    backups = sorted((iris_data_dir / "backups").iterdir())
    assert len(backups) == 2 and "podcast2" in backups[0].read_text()


async def test_newer_entries_win(tmp_path):
    await fill(tmp_path)
    old = tmp_path / "old.json"
    await iris("export", "--all", old)
    await call_tool("resolve_open_item", {"item_id": get_open_items(USER)[0]["id"]})
    await call_tool("save_session_summary", {
        "kind": "project", "title": "podcast", "summary": "Newer", "session_id": "s"})
    habit = load_habits(USER)[0].id
    await call_tool("record_observations", {"observations": [
        {"action": "contradict", "id": habit, "explicit": True}], "session_id": "t"})
    new = tmp_path / "new.json"
    await iris("export", "--all", new)

    for order in ((old,), (new, old), (old, new)):
        for file in order:
            await iris("import", file, "--keep")
        assert get_open_items(USER) == []
        assert get_summaries(USER, kind="project")[0]["summary"] == "Newer"
        assert not load_habits(USER)[0].is_active


async def test_profile_choice(tmp_path, new_computer):
    await fill(tmp_path)
    target = tmp_path / "context.json"
    await iris("export", "--all", target)
    await ProfileStore().save(UserProfile(id=USER, language="fr-FR"))
    await iris("import", target, "--keep")
    assert (await get_profile(USER)).language == "fr-FR"
    await iris("import", target, "--replace")
    assert (await get_profile(USER)).language == "de-DE"


async def test_privacy_setting_of_this_computer_counts(tmp_path, new_computer):
    await fill(tmp_path)
    target = tmp_path / "context.json"
    await iris("export", "--all", target)
    new_computer()
    await ProfileStore().save(UserProfile(id=USER, boundaries={"storage": STORAGE_RULES["no_storage"]}))
    assert "Only the profile" in await iris("import", target, "--keep")
    assert get_summaries(USER) == [] and load_activity(USER) == {}


async def test_damaged_files_change_nothing(tmp_path, iris_data_dir):
    await fill(tmp_path)
    target = tmp_path / "context.json"
    await iris("export", "--all", target)
    before = snapshot(iris_data_dir)
    good = json.loads(target.read_text())
    for change in ({"version": 2}, {"summaries": [{"title": "x"}]}, {"habits": [{"aspect": "odd"}]},
                   {"outputs": [{**good["outputs"][0], "embedding": [1.0]}]}):
        target.write_text(json.dumps({**good, **change}))
        with pytest.raises(src.profile_cli.ProfileError, match="Nothing was changed"):
            await iris("import", target, "--replace")
    assert snapshot(iris_data_dir) == before


async def test_export_never_overwrites(tmp_path):
    await fill(tmp_path)
    target = tmp_path / "context.json"
    target.write_text("mine")
    with pytest.raises(src.profile_cli.ProfileError, match="already exists"):
        await iris("export", "--all", target)
    assert target.read_text() == "mine"


def test_project_folders_move_to_the_new_home(monkeypatch, tmp_path):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    assert move_path("/Users/old/Projects/a", "/Users/old") == str(tmp_path / "Projects/a")
    assert move_path("C:\\Users\\old\\a", "C:\\Users\\old") == str(tmp_path / "a")
    assert move_path("/opt/a", "/Users/old") == "/opt/a"


async def test_moved_project_is_recognized(tmp_path, iris_data_dir, new_computer):
    """The folder is somewhere else on the new computer."""
    await fill(tmp_path)
    target = tmp_path / "context.json"
    await iris("export", "--all", target)
    new_computer()
    await iris("import", target)
    (tmp_path / "elsewhere").mkdir()
    moved = shutil.move(tmp_path / "podcast", tmp_path / "elsewhere/podcast")
    text = await on_start({"cwd": str(moved), "session_id": "new"})
    assert "Current project: podcast\n" in text and "Player" in text
    assert list(load_activity(USER)) == ["podcast"]
