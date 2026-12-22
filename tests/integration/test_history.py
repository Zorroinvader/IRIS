"""What happened when, on one device."""

from datetime import date

from src.history import build
from tests.helpers import call, save_profile


async def decide(text, **more):
    answer = await call("update_project_context", project="p", update=text, context="Grund", update_type="decision", **more)
    return answer.partition("decision [")[2][:6]


async def test_changed_decision_stays_visible():
    await save_profile()
    first = await decide("A")
    await decide("B", replaces=f"[{first}]")
    text = await call("get_history", project="P")
    assert f"**Decided**: A [{first}]" in text and "replaced by: B" in text and "↳ Grund" in text
    assert text.index(": A [") < text.index(": B [")
    assert "not reachable" not in text  # Never connected is no problem


async def test_wrong_values_store_nothing():
    await save_profile()
    for wrong in ({"replaces": "abc"}, {"happened": "gestern"}, {"happened": "2999-01-01"}):
        assert "Nothing was stored" in await call(
            "update_project_context", project="p", update="x", context="", update_type="decision", **wrong)
    assert "ERROR" in await call("get_history", **{"from": "montags"})
    assert "Nothing recorded" in await call("get_history")


async def test_item_is_opened_and_done():
    await save_profile()
    answer = await call("update_project_context", project="p", update="Backup", context="", update_type="open_item")
    await call("resolve_open_item", item_id=answer.partition("open_item [")[2][:6])
    await call("save_session_summary", kind="general", title="ffmpeg", summary="Use -c copy", session_id="s")
    text = await call("get_history")
    assert f"## {date.today()}" in text and "(p): Backup" in text
    assert "**Opened**" in text and "**Done**" in text and "**Topic**: ffmpeg: Use -c copy" in text


def test_chats_without_a_decision():
    for nothing in ("", "Nichts", "Nichts. Claudes Vorschlag: x"):
        [event] = build([("chat", {"title": "t", "date": "2026-01-01", "text": f"## Entschieden und warum\n{nothing}\n\n## Offen\nx"})])
        assert event["why"] == ""


def test_order_within_a_day():
    events = build([("update", {"timestamp": f"2026-01-02T0{n}:00:00", "happened": "2026-01-01", "project": "p",
                                "update": str(n), "update_type": "decision"}) for n in (2, 1, 3)])
    assert [event["text"] for event in events] == ["1", "2", "3"]
