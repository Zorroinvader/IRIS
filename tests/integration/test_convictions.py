"""Convictions from files next to the chat notes."""

import json

import pytest

from src.memory.convictions import import_convictions
from src.memory.habits import Observation, format_habits, load_habits, record_observations
from src.profile_cli import show_learned
from src.utils import get_iris_root, get_user_id
from tests.helpers import save_profile

USER = get_user_id()
TWO = ("2026-03-23, aaaaaaaa-07ed [O-Ton]: x", "2026-04-05, bbbbbbbb [bestätigt]: y")


@pytest.fixture
def inbox(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir()
    (get_iris_root() / "sync").mkdir(parents=True)
    (get_iris_root() / "sync" / "config.json").write_text(json.dumps({"inbox": str(folder), "share_private": True}))
    return folder


def write(inbox, name, *evidence, text="Offen leben.", topic="Auftreten", private="nein", against=()):
    (inbox / f"_ueberzeugung_{name}.md").write_text(
        f'---\nid: {name}\ntitel: "Titel {name}"\nbelege_dagegen: {len(against)}\nrelevant_wenn: "{topic}"\n'
        f"privat: {private}\ngeprueft: 2099-01-01\n---\n**Überzeugung:** {text}\n\n**Meine Worte:**\n- 23.03.: „mein Satz“\n\n"
        "## Alle Belege\n" + "".join(f"- {e}\n" for e in evidence)
        + "\n## Gegenbelege und Spannungen\n" + "".join(f"- {e}\n" for e in against),
        encoding="utf-8",
    )


def known():
    return {h.id: h for h in load_habits(USER)}


async def test_only_own_words_of_two_chats_make_a_conviction_sure(inbox):
    await save_profile()
    write(inbox, "01-a", *TWO)
    write(inbox, "02-b", TWO[0], "2026-04-05, cccccccc [Claude-Deutung]: z", "2026-04-06, dddddddd [Zusammenfassung]: z")
    write(inbox, "03-c", *TWO, private="ja")
    assert json.loads(await show_learned())["convictions"] == [
        {"text": "Titel 01-a: Offen leben.", "sure": True}, {"text": "Titel 02-b: Offen leben.", "sure": False},
    ]
    assert known()["u-01-a"].evidence == "Claude-App: mein Satz"


def test_claudes_objections_do_not_count_against(inbox):
    write(inbox, "01-a", *TWO, against=("2026-04-05, cccccccc [Claude-Deutung]: z", "2026-04-06, dddddddd [O-Ton]: z"))
    import_convictions(USER)
    assert known()["u-01-a"].contradicted_in == ["dddddddd"]


def test_a_changed_file_updates_and_keeps_later_evidence(inbox):
    write(inbox, "01-a", TWO[0])
    import_convictions(USER)
    record_observations(USER, "live", [Observation(action="confirm", id="u-01-a")])
    write(inbox, "01-a", TWO[0], text="Neu.")
    import_convictions(USER)
    [habit] = load_habits(USER)
    assert habit.text.endswith("Neu.") and habit.confirmed_in == ["aaaaaaaa", "live"]


def test_forgotten_private_and_deleted_ones_are_gone(inbox):
    for name in ("01-a", "02-b", "03-c", "04-d"):
        write(inbox, name, *TWO)
    import_convictions(USER)
    record_observations(USER, "live", [Observation(action="forget", id="u-01-a")])
    write(inbox, "02-b", *TWO, private="ja")
    (inbox / "_ueberzeugung_03-c.md").unlink()
    import_convictions(USER)
    assert set(known()) == {"u-04-d"}
    (inbox / "_ueberzeugung_04-d.md").unlink()
    for path in inbox.glob("*.md"):
        path.unlink()
    import_convictions(USER)
    assert set(known()) == {"u-04-d"}  # An empty folder is no order to forget everything


def test_a_broken_file_is_named_and_changes_nothing(inbox):
    write(inbox, "01-a", *TWO)
    import_convictions(USER)
    (inbox / "_ueberzeugung_01-a.md").write_text("kaputt")
    assert set(import_convictions(USER)) == {"_ueberzeugung_01-a.md"} and set(known()) == {"u-01-a"}


def test_only_few_and_only_about_the_topic(inbox):
    for n in range(5):
        write(inbox, f"0{n}-a", *TWO, topic="Jugendarbeit", text=f"Satz {n}.")
    write(inbox, "09-z", *TWO, topic="Musik", text="Klang.")
    import_convictions(USER)
    asked = "\n".join(format_habits(USER, query="Idee für die Jugendarbeit"))
    assert asked.count("Satz") == 3 and "Klang" not in asked
    assert "Satz" not in "\n".join(format_habits(USER, query="Docker startet nicht"))
