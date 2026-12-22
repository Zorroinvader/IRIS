"""Learning from notes about chats in the Claude app."""

import json

import pytest

from src.memory import chats
from src.memory.habits import Observation, format_habits, load_habits, record_observations
from src.memory.summaries import save_summary
from src.profile_cli import show_learned
from src.session import chats_to_learn, learn_from_chats
from src.utils import get_iris_root, get_user_id
from tests.helpers import save_profile

USER = get_user_id()
HABIT = {"action": "new", "aspect": "wants_to_see", "text": "Mag Gebrauchtes lieber als Neues.", "when": "Einkauf"}


def note(inbox, name, text, private="nein"):
    (inbox / f"{name}.md").write_text(
        f'---\nchat_id: {name}\ntitel: "Titel {name}"\ndatum: 2026-12-01\nprojekt: ""\nprivat: {private}\n---\n{text}\n',
        encoding="utf-8",
    )


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("IRIS_AUTOSAVE", "always")
    folder = tmp_path / "inbox"
    folder.mkdir()
    (get_iris_root() / "sync").mkdir(parents=True)
    (get_iris_root() / "sync" / "config.json").write_text(json.dumps({"inbox": str(folder)}))
    note(folder, "chat-one", "Ich wollte den Tisch   gebraucht kaufen.")
    note(folder, "chat-two", "Entschieden: gebrauchte Jacke statt neuer.")
    note(folder, "chat-secret", "Geheim", private="ja")
    return folder


async def take():
    return json.loads(await chats_to_learn())


async def learn(batch, *observations):
    return await learn_from_chats({"batch": batch, "reply": "```json\n" + json.dumps({"observations": observations}) + "\n```"})


async def test_a_pattern_of_two_chats_becomes_a_habit(inbox):
    await save_profile()
    taken = await take()
    assert "gebrauchte Jacke" in taken["prompt"] and "Geheim" not in taken["prompt"]
    assert not await chats_to_learn()  # Another session does not get the same notes
    await learn(
        taken["batch"],
        {**HABIT, "chat": "chat-one", "quote": "den Tisch gebraucht kaufen"},
        {**HABIT, "chat": "chat-two", "quote": "gebrauchte Jacke statt neuer", "explicit": True},
    )
    [habit] = load_habits(USER)
    assert habit.is_active and not habit.explicit
    assert habit.confirmed_in == ["chat-one", "chat-two"] and "Claude-App: gebrauchte Jacke" in habit.evidence
    assert not await chats_to_learn()

    note(inbox, "chat-two", "Entschieden: doch die neue Jacke.")  # Changed: read again, with what is known
    taken = await take()
    assert habit.id in taken["prompt"] and len(taken["batch"]) == 1
    await learn(taken["batch"], {"chat": "chat-two", "action": "contradict", "id": habit.id, "quote": "doch die neue Jacke"})
    assert load_habits(USER)[0].contradicted_in == ["chat-two"]


@pytest.mark.parametrize("second", [
    {"chat": "chat-two", "quote": "never written there"},
    {"chat": "chat-secret", "quote": "Titel chat-secret"},
    {"chat": "chat-one", "quote": "den Tisch gebraucht kaufen"},
])
async def test_invented_or_single_evidence_does_not_count(inbox, second):
    await save_profile()
    batch = (await take())["batch"]
    reply = await learn(batch, {**HABIT, "chat": "chat-one", "quote": "den Tisch gebraucht kaufen"}, {**HABIT, **second})
    assert "nothing new" in reply and load_habits(USER) == []


async def test_a_change_of_mind_ends_a_habit(inbox):
    await save_profile()
    for session in "abcd":
        record_observations(USER, session, [Observation(**HABIT)])
    batch = (await take())["batch"]
    seen = {"chat": "chat-one", "action": "contradict", "id": load_habits(USER)[0].id, "quote": "Ich wollte den Tisch"}
    await learn(batch, seen)
    assert load_habits(USER)[0].is_active
    note(inbox, "chat-one", "Ich wollte den Tisch jetzt doch neu.")
    await learn((await take())["batch"], {**seen, "changed": True})
    assert not load_habits(USER)[0].is_active


async def test_review_finds_what_is_outdated(inbox):
    await save_profile()
    taste = {"aspect": "cares_about", "text": "Mag dunkle Räume.", "when": "Wohnung einrichten"}
    for session in "abc":
        record_observations(USER, session, [Observation(action="new", **taste)])
    note(inbox, "chat-flat", "Entschieden: lieber heller Loft.")
    (inbox / "chat-flat.md").write_text((inbox / "chat-flat.md").read_text().replace("Titel chat-flat", "Wohnung neu planen"))
    await learn((await take())["batch"])
    review = await take()
    assert "Mag dunkle Räume" in review["prompt"] and "heller Loft" in review["prompt"]
    assert "gebrauchte Jacke" not in review["prompt"]  # Another topic
    assert not await chats_to_learn()
    await learn(review["batch"], {
        "chat": "chat-flat", "action": "contradict", "id": load_habits(USER)[0].id, "quote": "lieber heller Loft", "changed": True})
    assert not load_habits(USER)[0].is_active
    assert not await chats_to_learn()  # Once, until there are new notes


async def test_notes_never_delete_habits(inbox):
    await save_profile()
    record_observations(USER, "s", [Observation(**HABIT)])
    batch = (await take())["batch"]
    await learn(batch, {"chat": "chat-one", "action": "forget", "id": load_habits(USER)[0].id, "quote": "den Tisch gebraucht"})
    assert len(load_habits(USER)) == 1


async def test_unusable_reply_is_tried_again_later(inbox, monkeypatch):
    await save_profile()
    batch = (await take())["batch"]
    for reply in ("Sorry", '{"a": 1}', '{"observations": [3]}'):
        with pytest.raises(ValueError):
            await learn_from_chats({"batch": batch, "reply": reply})
    assert not await chats_to_learn()
    monkeypatch.setattr(chats, "CLAIM_SECONDS", -1)
    assert (await take())["batch"] == batch


async def test_tastes_show_up_only_for_a_query():
    for text, topic in [("Mag warme Düfte.", "Duftauswahl"), ("Mag rohes Holz.", "Einrichtung")]:
        for session in ("a", "b"):
            record_observations(USER, session, [Observation(action="new", aspect="cares_about", text=text, when=topic)])
    start = "\n".join(format_habits(USER))
    assert "Duftauswahl" in start and "warme" not in start
    asked = "\n".join(format_habits(USER, query="Welcher Duft passt?"))
    assert asked.index("warme") < asked.index("Holz")


async def test_wishes_for_one_project_do_not_crowd_the_others():
    save_summary(USER, "s", "project", "Theia", "x")
    for n in range(6):
        record_observations(USER, "s", [Observation(
            action="new", aspect="wants_to_see", text=f"Theia wish {n}", when="Theia-Eingang", explicit=True)])
    for session in ("a", "b"):
        record_observations(USER, session, [Observation(**HABIT)])
    assert "Gebrauchtes" in str(format_habits(USER, "IRIS")) and "wish" not in str(format_habits(USER, "IRIS"))
    assert "wish" in str(format_habits(USER, "Theia")) and "Gebrauchtes" not in str(format_habits(USER, "Theia"))
    assert "Gebrauchtes" in str(format_habits(USER)) and "wish" in str(format_habits(USER))


async def test_the_profile_shows_what_chats_taught(inbox):
    await save_profile()
    assert json.loads(await show_learned()) == {"read": 0, "total": 2, "learned": [], "convictions": []}
    record_observations(USER, "live", [Observation(action="new", aspect="wants_to_see", text="Live", explicit=True)])
    batch = (await take())["batch"]
    await learn(
        batch,
        {**HABIT, "chat": "chat-one", "quote": "den Tisch gebraucht"},
        {**HABIT, "chat": "chat-two", "quote": "gebrauchte Jacke statt neuer"},
    )
    assert json.loads(await show_learned()) == {
        "read": 2, "total": 2, "learned": [{"topic": "Einkauf", "text": HABIT["text"]}], "convictions": []
    }


async def test_the_profile_shows_nothing_learned_if_storing_is_off(inbox):
    assert json.loads(await show_learned())["total"] == 0  # No profile, no permission
