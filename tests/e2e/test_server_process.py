"""The real server process over stdio, as Claude uses it."""

import asyncio
import json
import re

from src.profile import get_profile
from src.server import INSTRUCTIONS
from src.storage.file_store import get_output_store
from src.tools.project_context import load_project_updates
from src.utils import get_user_id
from tests.helpers import ask, save_profile, server

TOOLS = {
    "get_context", "log_output", "check_draft", "validate_fresh_context", "start_onboarding", "store_answer",
    "get_next_question", "complete_onboarding", "get_feedback_categories", "apply_feedback_change",
    "update_project_context", "query_project_context", "get_project_signals", "resolve_open_item",
    "save_session_summary", "record_observations", "get_history",
}


async def test_what_the_server_offers(iris_data_dir):
    async with server(iris_data_dir) as client:
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == TOOLS
        assert all(t.description and t.inputSchema["type"] == "object" for t in tools)
        for resource in (await client.list_resources()).resources:
            assert (await client.read_resource(resource.uri)).contents[0].text
        for prompt in (await client.list_prompts()).prompts:
            assert (await client.get_prompt(prompt.name)).messages


async def test_protocol_names_only_existing_tools(iris_data_dir):
    """Instructions must not send the LLM to tools that are gone."""
    async with server(iris_data_dir) as client:
        text = (await client.read_resource("iris://protocol")).contents[0].text
    named = set(re.findall(r"\b([a-z]+(?:_[a-z]+)+)\(", text + INSTRUCTIONS))
    assert named <= TOOLS, named - TOOLS


async def test_wrong_calls_do_not_stop_the_server(iris_data_dir):
    await save_profile()
    async with server(iris_data_dir) as client:
        for name, arguments in (
            ("no_such_tool", {}),
            ("get_context", {}),
            ("get_context", {"query": 5}),
            ("log_output", {"content": "x", "context": "y", "output_type": "nonsense"}),
            ("query_project_context", {"days": -1}),
            ("save_session_summary", {"kind": "odd", "title": "t", "summary": "s"}),
            ("record_observations", {"observations": [{"action": "odd"}]}),
        ):
            assert (await client.call_tool(name, arguments)).isError, name
        assert "User Profile" in await ask(client, "get_context", query="x" * 100_000)


async def test_everything_survives_a_restart(iris_data_dir):
    async with server(iris_data_dir) as client:
        await ask(client, "start_onboarding", user_id="x")
        for target, answer in (("role", {"answer": "Baker"}), ("ai_usage", {"answer": "Recipes"})):
            await ask(client, "store_answer", user_id="x", target_id=target, answer=answer)

    async with server(iris_data_dir) as client:  # In the middle of the onboarding
        for target, option in (("language", "de"), ("privacy", "store_all")):
            await ask(client, "store_answer", user_id="x", target_id=target, answer={"chosen_option": option})
        assert "completed" in await ask(client, "complete_onboarding", user_id="x", skip_remaining=True)
        await ask(client, "log_output", content="Sauerteig: 24 Stunden", context="Rezept")
        await ask(client, "save_session_summary", kind="project", title="Laden", summary="Miete geklärt")

    async with server(iris_data_dir) as client:
        context = await ask(client, "get_context", query="Sauerteig")
    for expected in ("de-DE", "24 Stunden", "Miete geklärt", "Laden"):
        assert expected in context


async def test_parallel_sessions_keep_everything(iris_data_dir):
    """Several Claude windows write at the same time, each with its own server."""
    await save_profile(language="de-DE")
    rounds = 8

    async def session(number):
        async with server(iris_data_dir) as client:
            for i in range(rounds):
                replies = [
                    await ask(client, "log_output", content=f"text {number}-{i}", context="same"),
                    await ask(client, "update_project_context", project=f"P{number}", update=f"u{i}",
                              context="", update_type="status_update"),
                    await ask(client, "apply_feedback_change", category="proactivity",
                              change_type="less_proactive", user_feedback="f", reasoning="r"),
                ]
                assert not [r for r in replies if "rror" in r], replies

    await asyncio.gather(*(session(n) for n in range(4)))

    user = get_user_id()
    outputs = await get_output_store().list_all(user)
    assert len(outputs) == 4 * rounds
    assert len({o["id"] for o in outputs}) == 4 * rounds
    assert {p: len(u) for p, u in load_project_updates(user).items()} == {f"P{n}": rounds for n in range(4)}
    profile = await get_profile(user)
    assert profile.language == "de-DE" and len(profile.boundaries) == 1
    assert set(profile.current_projects) == {"P0", "P1", "P2", "P3"}
    log = json.loads((iris_data_dir / f"data/feedback/{user}_changes.json").read_text())
    assert len(log) == 4 * rounds
