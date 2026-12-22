"""Files on disk: create, read, delete, special characters, parallel writers."""

import asyncio
import json
import time
from uuid import uuid4

import pytest

from src.memory import clear_stm, format_ltm_for_llm, format_stm_for_llm, get_recent_messages, store_message
from src.memory.summaries import get_summaries, get_summaries_path, save_summary, search_summaries
from src.onboarding.schema import OnboardingSession
from src.onboarding.store import get_onboarding_store
from src.profile import ProfileStore, UserProfile
from src.storage.file_store import get_output_store, get_profile_store
from src.tools.feedback_categories import handle_apply_feedback_change
from src.utils import file_lock

TEXT = "Grüße 👋 „Zitat“\n\tZeile 2 \\ / \" '"


async def test_outputs():
    user, store = uuid4(), get_output_store()
    first = await store.create(user, TEXT, TEXT, "email")
    await store.create(user, "b", "../../etc/passwd")
    assert (await store.read(user, first["id"]))["content"] == TEXT
    assert [o["id"] for o in await store.list_all(user)] == ["001", "002"]
    assert await store.list_all(uuid4()) == []
    assert await store.delete(user, "001") and not await store.delete(user, "001")
    assert await store.read(user, "001") is None
    assert (await store.create(user, "c", "c"))["id"] == "003"
    assert all(p.parent.name == str(user) for p in store.outputs_dir.rglob("*.json"))


@pytest.mark.parametrize("make", [ProfileStore, get_profile_store])
async def test_profiles(make):
    store, profile = make(), UserProfile(boundaries={"x": TEXT})
    await store.create(profile)
    with pytest.raises((FileExistsError, ValueError)):
        await store.create(profile)
    assert (await store.read(profile.id)).boundaries == {"x": TEXT}
    assert await store.list_all() == [profile.id]
    assert await store.delete(profile.id) and not await store.delete(profile.id)
    assert not await store.exists(profile.id)


def test_onboarding_sessions():
    store = get_onboarding_store()
    assert store.get_active_session("u") is None and not store.has_completed_onboarding("u")
    session = OnboardingSession(user_id="u", session_id="s", role=TEXT)
    store.save_session(session)
    assert store.get_active_session("u").role == TEXT
    session.complete()
    store.save_session(session)
    assert store.has_completed_onboarding("u")
    assert store.get_latest_completed_session("u").session_id == "s"
    assert len(store.list_sessions("u")) == 2
    assert store.delete_active_session("u") and not store.delete_active_session("u")


def test_summaries():
    user = uuid4()
    save_summary(user, "a", "general", "Brot", "Teig 24 Stunden gehen lassen")
    save_summary(user, "a", "general", "brot", "Teig 48 Stunden gehen lassen")
    save_summary(user, "b", "project", "IRIS", TEXT)
    assert [s["summary"] for s in get_summaries(user, kind="project", title="iris")] == [TEXT]
    assert len(get_summaries(user)) == 2 and len(get_summaries(user, limit=1)) == 1
    assert "48" in search_summaries(user, "Teig")[0]["summary"]
    assert search_summaries(user, "quantum") == [] == search_summaries(uuid4(), "x")

    (get_summaries_path(user) / "broken.json").write_text("{")
    assert len(get_summaries(user)) == 2


def test_short_term_memory():
    user = uuid4()
    for i in range(12):
        store_message(user, "user", f"m{i}")
    assert [m["content"] for m in get_recent_messages(user)] == [f"m{i}" for i in range(2, 12)]
    assert "**User**" in format_stm_for_llm(get_recent_messages(user, 1))
    clear_stm(user)
    assert "No recent" in format_stm_for_llm(get_recent_messages(user))


def test_project_memory_format():
    assert "No long-term" in format_ltm_for_llm([])
    text = format_ltm_for_llm([{"project": "P", "timestamp": "2026-01-02T03:04:05", "update": "u", "context": "c"}])
    assert "### P" in text and "**2026-01-02** — u" in text and "↳ c" in text


def test_lock_left_by_a_crash_does_not_block(tmp_path):
    target = tmp_path / "f.json"
    lock = tmp_path / "f.json.lock"
    lock.touch()
    start = time.monotonic()
    with file_lock(target, wait=0.2):
        pass
    assert time.monotonic() - start < 2
    assert lock.exists()  # Not ours
    with file_lock(target, wait=2, stale=0):
        pass
    assert not lock.exists()


async def test_interrupted_write_keeps_the_old_profile(monkeypatch):
    profile, store = UserProfile(language="de-DE"), ProfileStore()
    await store.save(profile)

    def fail(*_, **__):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(json, "dumps", fail)
        with pytest.raises(OSError):
            await store.save(profile)
    assert (await store.read(profile.id)).language == "de-DE"


async def test_profile_saves_at_the_same_time():
    profile, store = UserProfile(), ProfileStore()
    await asyncio.gather(*(store.save(profile.model_copy()) for _ in range(25)))
    assert await store.read(profile.id)
    assert [p.name for p in store.data_dir.iterdir()] == [f"{profile.id}.json"]


async def test_tool_calls_at_the_same_time():
    """Claude often calls several tools at once: no change may get lost, and no call may wait long."""
    profile, store = UserProfile(), ProfileStore()
    await store.save(profile)
    start = time.monotonic()
    await asyncio.gather(*(
        handle_apply_feedback_change(
            {"category": c, "change_type": t, "user_feedback": "f", "reasoning": "r"}, profile.id)
        for c, t in (("response_length", "make_shorter"), ("format_preference", "paragraphs"),
                     ("tone", "casual"), ("proactivity", "less_proactive"), ("explanation_style", "full_context"))
    ))
    saved = await store.read(profile.id)
    assert len(saved.boundaries) == 3
    assert (saved.tone[0].value, saved.format_preference.value) == ("casual", "paragraphs")
    assert time.monotonic() - start < 2
