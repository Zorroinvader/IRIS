"""Every change the LLM can make to the profile, and the older feedback analysis."""

import json

import pytest

from src.profile import Tone, get_profile
from src.tools.feedback_categories import FEEDBACK_CATEGORIES
from src.utils import get_user_id
from tests.helpers import call, call_json, save_profile

CHANGES = [(c, t) for c, spec in FEEDBACK_CATEGORIES.items() for t in spec["change_types"]]


async def change(category, change_type):
    return await call("apply_feedback_change", category=category, change_type=change_type,
                      user_feedback="f", reasoning="r")


@pytest.mark.parametrize("category, change_type", CHANGES)
async def test_every_offered_change_works(category, change_type, iris_data_dir):
    before = (await save_profile(language="de-DE", tone=[Tone.FORMAL], boundaries={"own": "rule"})).model_dump()
    assert "Profile updated" in await change(category, change_type)

    after = (await get_profile(get_user_id())).model_dump()
    changed = {k for k in after if after[k] != before[k]} - {"updated_at"}
    assert changed and changed <= {"tone", "format_preference", "boundaries"}
    assert after["boundaries"]["own"] == "rule"

    log = json.loads((iris_data_dir / f"data/feedback/{get_user_id()}_changes.json").read_text())
    assert [(e["category"], e["change_type"]) for e in log] == [(category, change_type)]


async def test_opposite_changes_replace_each_other():
    await save_profile()
    for category, first, second in (
        ("response_length", "make_shorter", "make_longer"),
        ("proactivity", "less_proactive", "more_proactive"),
        ("explanation_style", "minimal_context", "full_context"),
    ):
        await change(category, first)
        once = dict((await get_profile(get_user_id())).boundaries)
        await change(category, second)
        twice = (await get_profile(get_user_id())).boundaries
        assert twice.keys() == once.keys() and twice != once


async def test_categories_are_listed_and_unknown_ones_refused():
    assert (await call_json("get_feedback_categories"))["categories"].keys() == FEEDBACK_CATEGORIES.keys()
    assert "No profile" in await change("tone", "casual")
    await save_profile()
    assert "Unknown change type" in await change("tone", "pirate")
    assert "Unknown change type" in await change("nonsense", "casual")


