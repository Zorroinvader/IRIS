"""iris-profile: reload, export, import."""

import json
import shutil
import sys
from uuid import uuid4

import pytest

import src.profile_cli
from src.profile import ProfileStore, UserProfile
from src.utils import get_user_id


@pytest.fixture
def iris(monkeypatch, capsys):
    def run(*arguments):
        monkeypatch.setattr(sys, "argv", ["iris-profile", *map(str, arguments)])
        code = src.profile_cli.main()
        output = capsys.readouterr()
        assert bool(output.err) == (code != 0)
        return code, output.out + output.err

    return run


def own_file(data_dir):
    return data_dir / f"data/profiles/{get_user_id()}.json"


def write(path, **fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(UserProfile(**fields).model_dump_json(), encoding="utf-8")
    return path


def test_profile_from_another_terminal(iris, iris_data_dir):
    code, text = iris("reload")
    assert code == 1 and "/startIris" in text
    write(own_file(iris_data_dir), id=get_user_id(), language="de-DE")
    code, text = iris("reload")
    assert code == 0 and "language de-DE" in text


def test_move_to_another_computer(iris, iris_data_dir, tmp_path):
    write(own_file(iris_data_dir), id=uuid4(), language="de-DE", boundaries={"x": "Grüße"})
    assert iris("export", tmp_path)[0] == 0
    exported = tmp_path / "iris-profile.json"
    assert iris("export", exported)[0] == 1  # Never overwrites

    shutil.rmtree(iris_data_dir)
    code, text = iris("import", exported)
    assert code == 0 and "Grüße" in text
    saved = json.loads(own_file(iris_data_dir).read_text(encoding="utf-8"))
    assert saved["id"] == str(get_user_id()) and saved["language"] == "de-DE"


def test_existing_profile_needs_a_yes(iris, iris_data_dir, tmp_path):
    own = write(own_file(iris_data_dir), id=get_user_id(), language="en-US")
    before = own.read_bytes()
    other = write(tmp_path / "other.json", language="de-DE")

    code, text = iris("import", other)
    assert code == 1 and "de-DE" in text and own.read_bytes() == before

    for _ in range(2):
        assert iris("import", other, "--replace")[0] == 0
    assert json.loads(own.read_text())["language"] == "de-DE"
    backups = sorted(own.parent.glob("*.bak"))
    assert len(backups) == 2 and backups[0].read_bytes() == before


async def test_backup_is_not_a_profile(iris_data_dir, tmp_path):
    from src.profile_cli import import_profile

    write(own_file(iris_data_dir), id=get_user_id())
    await import_profile(write(tmp_path / "o.json"), replace=True)
    assert await ProfileStore().list_all() == [get_user_id()]


def test_folders(iris, iris_data_dir, tmp_path):
    folder = tmp_path / "usb" / ".iris"
    write(folder / "data/profiles/a.json", language="de-DE")
    assert iris("import", tmp_path / "usb")[0] == 0
    write(folder / "data/profiles/b.json")
    code, text = iris("import", folder, "--replace")
    assert code == 1 and "a.json" in text and "b.json" in text


def test_copied_folder_names_the_import(iris, iris_data_dir):
    foreign = write(iris_data_dir / f"data/profiles/{uuid4()}.json", language="de-DE")
    code, text = iris("reload")
    assert code == 1 and f'import "{foreign}"' in text
    assert iris("import", foreign)[0] == 0


@pytest.mark.parametrize("content", ["{", "[]", "{}", '{"mcpServers": {}}', "\xff",
                                     '{"language": "de", "tone": ["pirate"], "boundaries": {}}'])
def test_other_files_are_refused(iris, tmp_path, content):
    path = tmp_path / "x.json"
    path.write_bytes(content.encode("latin-1"))
    code, text = iris("import", path)
    assert code == 1 and "Not an IRIS profile" in text


def test_missing_file_and_profile(iris, tmp_path):
    assert "Cannot read" in iris("import", tmp_path / "gone.json")[1]
    assert "no profile to export" in iris("export", tmp_path / "x.json")[1]
