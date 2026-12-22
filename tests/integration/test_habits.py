"""Learning habits from conversations, and using them in later ones."""

import io
import json
from datetime import timedelta

import pytest

from src.memory import habits
from src.profile import ProfileStore, UserProfile
from src.profile.schema import STORAGE_RULES
from src.server import call_tool
from src.session import main, on_start
from src.utils import get_user_id

NEW = {"action": "new", "aspect": "wants_to_see", "text": "Wants sources with each claim", "when": "research"}


@pytest.fixture(autouse=True)
async def profile():
    await ProfileStore().save(UserProfile(id=get_user_id()))


async def record(session, *observations):
    return (await call_tool("record_observations", {
        "observations": list(observations), "session_id": session}))[0].text


async def context(tmp_path):
    return await on_start({"cwd": str(tmp_path), "session_id": "reader"})


async def learn(*sessions, **fields):
    for session in sessions:
        await record(session, {**NEW, **fields})
    return habits.load_habits(get_user_id())[0].id


async def test_one_session_is_not_enough(tmp_path):
    for _ in range(5):  # The same signal, noticed after several answers
        await learn("a")
    assert NEW["text"] not in await context(tmp_path)
    await learn("b")
    assert f"{NEW['text']} (when: research)" in await context(tmp_path)
    assert NEW["text"] in (await call_tool("get_context", {"query": "x"}))[0].text
    assert len(habits.load_habits(get_user_id())) == 1


async def test_what_the_user_states_counts_at_once(tmp_path):
    await learn("a", explicit=True)
    assert NEW["text"] in await context(tmp_path)


async def test_confirming_by_id_activates(tmp_path):
    habit = await learn("a")
    await record("b", {"action": "confirm", "id": habit})
    assert NEW["text"] in await context(tmp_path)


async def test_habits_that_miss_are_dropped_and_can_come_back(tmp_path):
    habit = await learn("a", "b")
    await record("c", {"action": "contradict", "id": habit})
    assert NEW["text"] in await context(tmp_path)  # 2 for, 1 against
    await record("d", {"action": "contradict", "id": habit})
    assert NEW["text"] not in await context(tmp_path)
    await record("e", {"action": "confirm", "id": habit})
    assert NEW["text"] in await context(tmp_path)


async def test_the_user_overrules_the_evidence(tmp_path):
    habit = await learn("a", "b", "c", explicit=True)
    await record("d", {"action": "contradict", "id": habit, "explicit": True})
    assert NEW["text"] not in await context(tmp_path)


async def test_old_habits_are_not_used(tmp_path, monkeypatch):
    await learn("a", "b")
    later = habits.utc_now() + habits.MAX_AGE + timedelta(days=1)
    monkeypatch.setattr(habits, "utc_now", lambda: later)
    assert NEW["text"] not in await context(tmp_path)


async def test_only_a_few_are_shown_and_kept(tmp_path):
    for i in range(habits.MAX_STORED + 5):
        await record("a", {**NEW, "text": f"Habit {i}", "explicit": True})
    assert (await context(tmp_path)).count("] Habit ") == habits.MAX_SHOWN
    assert len(habits.load_habits(get_user_id())) == habits.MAX_STORED


async def test_user_can_see_and_delete(tmp_path):
    habit = await learn("a")
    shown = await record("a")
    assert NEW["text"] in shown and "not sure yet" in shown
    assert "forgotten" in await record("a", {"action": "forget", "id": habit})
    assert "Nothing learned yet" in await record("a")


async def test_unusable_observations_change_nothing():
    assert "Error" in await record("a", NEW, {"action": "new", "text": "no aspect"})
    assert "Error" in await record("a", {"action": "confirm"})
    assert "nothing new" in await record("a", {"action": "confirm", "id": "gone"})
    assert habits.load_habits(get_user_id()) == []


async def test_privacy_stops_learning_and_use(tmp_path):
    await learn("a", "b")
    await ProfileStore().save(UserProfile(
        id=get_user_id(), boundaries={"storage": STORAGE_RULES["preferences_only"]}))
    assert "Not stored" in await record("c", NEW)
    assert NEW["text"] not in await context(tmp_path)
    assert NEW["text"] not in (await call_tool("get_context", {"query": "x"}))[0].text


def test_command_lists_habits_for_the_check(monkeypatch, capsys):
    import asyncio

    asyncio.run(learn("a"))
    monkeypatch.setattr("sys.argv", ["iris-session", "--habits"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({})))
    assert main() == 0
    assert NEW["text"] in capsys.readouterr().out


def _stated(text: str, when: str, aspect: str = "asks_for") -> str:
    """A habit the user stated outright, so it is active at once. Returns its id."""
    from src.memory.habits import Observation, load_habits, record_observations

    record_observations(get_user_id(), "s", [Observation(action="new", aspect=aspect, text=text, when=when, explicit=True)])
    return next(h.id for h in load_habits(get_user_id()) if h.text == text)


async def test_habits_for_a_query_follow_its_topic():
    """A habit about perfume does not show up in a question about a server."""
    from src.memory.habits import MAX_CLOSE, format_habits

    user = get_user_id()
    perfume = _stated("Fragt nach Duftkombinationen.", "Parfum, Duftkombination")
    local_ai = _stated("Will KI lokal laufen lassen.", "lokale KI")
    always = _stated("Will die wichtigste Ursache zuerst.", "")
    fillers = [_stated(f"Filler {n}.", f"Thema{n}", "answers_like") for n in range(MAX_CLOSE)]

    # Without Gaia only shared words reorder, nothing is left out
    offline = "\n".join(format_habits(user, query="Läuft die lokale KI?"))
    assert offline.index("lokal laufen") < offline.index("Duftkombinationen")

    # Gaia's order: the perfume habit is far, the others closer
    order = [local_ai, *fillers, perfume]
    online = "\n".join(format_habits(user, query="Server startet nicht", order=order))
    assert "lokal laufen" in online and "wichtigste Ursache" in online  # Closest, and one for any situation
    assert "Duftkombinationen" not in online
    # Shared words still count, however far Gaia put it
    assert "Duftkombinationen" in "\n".join(format_habits(user, query="Welche Duftkombination?", order=order))
    assert always  # Kept without a situation


async def test_convictions_need_closeness_or_a_shared_word():
    from src.memory.habits import Observation, format_habits, load_habits, record_observations

    user = get_user_id()
    record_observations(user, "s", [Observation(
        action="new", aspect="cares_about", text="Bildung ist Befreiung.", when="Pädagogik", explicit=True)])
    conviction = next(h for h in load_habits(user))
    conviction.id = "u-" + conviction.id  # Convictions carry this prefix
    from src.memory.habits import store_habits
    store_habits(user, [conviction])
    assert "Befreiung" not in "\n".join(format_habits(user, query="Docker", order=[]))
    assert "Befreiung" in "\n".join(format_habits(user, query="Docker", order=[conviction.id]))
