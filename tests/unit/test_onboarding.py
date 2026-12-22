"""Onboarding for every kind of user, every option, and interrupted runs."""

import pytest

from src.onboarding.targets import get_all_targets
from src.profile import allows_content_storage, get_profile
from src.utils import get_user_id
from tests.helpers import call, call_json, save_profile

ROLES = {
    "code_heavy": ("Backend software engineer", "Coding and debugging"),
    "communication_heavy": ("Team manager", "Writing emails"),
    "architecture": ("Solution architect", "System design decisions"),
    "general": ("Baker", "Recipes"),
}
OPTIONS = [
    (target_id, option["value"])
    for target_id, target in get_all_targets().items()
    for option in target.question_template.options or []
]


async def start(role="Baker", usage="Recipes"):
    """Answer the two anchor questions, return the reply with the next question."""
    await call("start_onboarding")
    await call("store_answer", target_id="role", answer={"answer": role})
    return await call_json("store_answer", target_id="ai_usage", answer={"answer": usage})


async def finish(reply, **answers):
    """Answer everything that is asked. Returns the asked target IDs."""
    asked = []
    while question := reply.get("next_question"):
        target = question["target_id"]
        asked.append(target)
        options = question.get("options")
        default = {"chosen_option": options[0]["value"]} if options else {"answer": "Something"}
        reply = await call_json("store_answer", target_id=target, answer=answers.get(target, default))
        assert "error" not in reply, reply
    return asked


@pytest.mark.parametrize("kind", ROLES)
async def test_every_kind_of_user_gets_a_profile(kind):
    reply = await start(*ROLES[kind])
    assert reply["profile_type"] == kind
    asked = await finish(reply)
    assert {"language", "privacy", "proactivity", "learning_approach", "current_focus"} <= set(asked)
    assert len(asked) == len(set(asked)) == reply["questions_selected"] <= 8

    assert (await call_json("complete_onboarding"))["status"] == "completed"
    profile = await get_profile(get_user_id())
    assert profile.recent_context == f"Profile type: {kind}"
    assert {"storage", "proactivity"} <= profile.boundaries.keys()


@pytest.mark.parametrize("target", sorted({t for t, _ in OPTIONS}))
def test_every_option_reaches_the_profile(target):
    """No answer may be dropped: each option leads to a profile of its own."""
    from src.onboarding.profile_generation import generate_profile_from_session
    from src.onboarding.schema import OnboardingSession

    def profile(chosen):
        session = OnboardingSession(user_id="u", session_id="s", targets=get_all_targets())
        session.add_answer(target, {"chosen_option": chosen})
        return generate_profile_from_session(session).model_dump(
            exclude={"created_at", "updated_at", "confidence", "recent_context"})

    values = [v for t, v in OPTIONS if t == target]
    assert len({repr(profile(v)) for v in values}) == len(values)


@pytest.mark.parametrize("value, allowed", [("store_all", True), ("preferences_only", False), ("no_storage", False)])
async def test_privacy_options(value, allowed):
    await finish(await start(), privacy={"chosen_option": value})
    await call("complete_onboarding")
    assert allows_content_storage(await get_profile(get_user_id())) == allowed


@pytest.mark.parametrize("text", ["Bitte nichts speichern", "nothing at all", "no"])
async def test_free_text_never_counts_as_consent(text):
    await start()
    reply = await call_json("store_answer", target_id="privacy", answer={"answer": text})
    assert "error" in reply and "no_storage" in reply["error"]


async def test_no_profile_without_the_privacy_answer():
    await start(*ROLES["code_heavy"])
    for target in ("language", "technical_depth", "code_documentation_style"):
        await call("store_answer", target_id=target, answer={"chosen_option": "adaptive"})
    await call("store_answer", target_id="current_focus", answer={"answer": "IRIS"})
    for skip in (False, True):
        assert "error" in await call_json("complete_onboarding", skip_remaining=skip)
    assert await get_profile(get_user_id()) is None


async def test_interrupted_onboarding_resumes():
    reply = await start()
    expected = reply["next_question"]["target_id"]
    again = await call_json("start_onboarding")
    assert again["status"] == "resumed"
    assert again["next_question"]["target_id"] == expected
    assert (await call_json("get_next_question"))["target_id"] == expected


async def test_wrong_calls_are_explained():
    assert "No active" in (await call_json("store_answer", target_id="role", answer={"answer": "x"}))["error"]
    assert "No active" in (await call_json("complete_onboarding"))["error"]
    await call("start_onboarding")
    assert "Unknown target" in (await call_json("store_answer", target_id="x", answer={"answer": "x"}))["error"]
    assert "Cannot complete" in (await call_json("complete_onboarding"))["error"]


async def test_second_onboarding_replaces_the_profile():
    await save_profile(language="en-US", boundaries={"old": "rule"})
    await finish(await start(), language={"chosen_option": "de"})
    await call("complete_onboarding")
    profile = await get_profile(get_user_id())
    assert profile.language == "de-DE" and "old" not in profile.boundaries


async def test_stopping_early_is_the_users_decision():
    await start()
    for target, option in (("language", "de"), ("privacy", "store_all")):
        await call("store_answer", target_id=target, answer={"chosen_option": option})
    refused = await call_json("complete_onboarding")
    assert "proactivity" in refused["questions_remaining"] and refused["next_question"]
    assert (await call_json("complete_onboarding", skip_remaining=True))["status"] == "completed"


BOTH = next(o for o in get_all_targets()["language"].question_template.options if o["value"] == "both")


@pytest.mark.parametrize("answer", [{"chosen_option": "both"}, {"answer": BOTH["label"]}])
async def test_both_languages(answer):
    await finish(await start(), language=answer)
    await call("complete_onboarding")
    profile = await get_profile(get_user_id())
    assert profile.language == "de, en"
    assert "German or English" in profile.boundaries["language"]
