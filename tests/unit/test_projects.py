"""Project timeline: dates, names, queries."""

from datetime import timedelta

import src.tools.project_context as project_context
from src.profile import get_profile
from src.utils import get_user_id, utc_now
from tests.helpers import call, call_json, save_profile


async def log(project, update, update_type="status_update", context=""):
    return await call("update_project_context", project=project, update=update, context=context,
                      update_type=update_type)


async def log_at(monkeypatch, days, *arguments):
    with monkeypatch.context() as patch:
        patch.setattr(project_context, "utc_now", lambda: utc_now() - timedelta(days=days))
        await log(*arguments)


async def test_history(monkeypatch):
    await save_profile()
    await log_at(monkeypatch, 20, "IRIS", "Old step")
    await log("iris", "New step", "major_change", "Details")
    await log("Podcast", "Episode 1")

    recent = await call("query_project_context", project="Iris")
    assert "New step" in recent and "↳ Details" in recent and "Old step" not in recent
    longer = await call("query_project_context", project="IRIS", days=30)
    assert longer.index("New step") < longer.index("Old step")
    everything = await call("query_project_context")
    assert "## IRIS" in everything and "## Podcast" in everything
    assert "No updates" in await call("query_project_context", project="Unknown")
    assert "New step" in await call("get_context", query="anything")


async def test_nothing_logged_yet():
    await save_profile()
    assert "No project updates" in await call("query_project_context")
    assert (await call_json("get_project_signals"))["signals"]


async def test_inactive_projects_leave_the_profile(monkeypatch):
    await save_profile(current_projects=["From onboarding"])
    await log_at(monkeypatch, 40, "Sleeping", "x")
    await log("Active", "x")
    assert (await get_profile(get_user_id())).current_projects == ["Active", "From onboarding"]


async def test_open_items_are_resolved_once():
    await save_profile()
    reply = await log("IRIS", "Write tests", "open_item")
    item = reply.split("[")[1].split("]")[0]
    assert "Done: Write tests" in await call("resolve_open_item", item_id=f"[{item}]")
    assert "No open item" in await call("resolve_open_item", item_id=item)
