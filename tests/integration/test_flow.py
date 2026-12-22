"""The whole flow through the server's own tool dispatcher."""

import json

from src.profile import Tone, get_profile
from src.server import call_tool
from src.utils import get_user_id

ANSWERS = {
    "role": {"answer": "Product Manager"},
    "ai_usage": {"answer": "Writing emails"},
    "language": {"chosen_option": "de"},
    "privacy": {"chosen_option": "store_all"},
    "current_focus": {"answer": "Building a podcast app"},
    "communication_formality": {"chosen_option": "direct"},
    "explanation_depth": {"chosen_option": "business_focused"},
    "documentation_style": {"chosen_option": "concise"},
    "learning_approach": {"chosen_option": "example_first"},
    "proactivity": {"chosen_option": "proactive"},
}


async def call(name, **arguments):
    return (await call_tool(name, arguments))[0].text


async def call_json(name, **arguments):
    text = await call(name, **arguments)
    return json.loads(text[text.index("{"):])


async def onboard(**changes):
    answers = {**ANSWERS, **changes}
    question = (await call_json("start_onboarding"))["question"]
    while question:
        reply = await call_json(
            "store_answer", target_id=question["target_id"], answer=answers[question["target_id"]]
        )
        question = reply.get("next_question")
    return await call_json("complete_onboarding")


async def test_tools_require_onboarding():
    for name, arguments in {
        "get_context": {"query": "x"},
        "log_output": {"content": "x", "context": "x"},
        "check_draft": {"draft": "x", "context": "x"},
        "update_project_context": {"project": "p", "update": "u"},
    }.items():
        assert "ONBOARDING_REQUIRED" in await call(name, **arguments)


async def test_onboarding_creates_profile():
    assert (await onboard())["status"] == "completed"

    profile = await get_profile(get_user_id())
    assert profile.language == "de-DE"
    assert profile.current_projects == ["Building a podcast app"]
    assert "direct" in profile.boundaries["messages"]


async def test_empty_answer_is_refused():
    await call("start_onboarding")
    assert "error" in await call_json("store_answer", target_id="role", answer={})


async def test_failed_save_keeps_the_answers(monkeypatch):
    from src.profile.store import ProfileStore

    async def fail(self, profile):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(ProfileStore, "save", fail)
        assert (await onboard())["status"] == "error"

    assert (await call_json("complete_onboarding"))["status"] == "completed"


async def test_profile_survives_project_update_and_feedback():
    await onboard()
    await call("update_project_context", project="IRIS", update="Fixed", context="", update_type="status_update")
    for _ in range(2):
        await call("apply_feedback_change", category="response_length", change_type="make_shorter",
                   user_feedback="too long", reasoning="explicit")
    await call("apply_feedback_change", category="tone", change_type="casual",
               user_feedback="too formal", reasoning="explicit")
    await call("apply_feedback_change", category="format_preference", change_type="paragraphs",
               user_feedback="no lists", reasoning="explicit")

    profile = await get_profile(get_user_id())
    assert profile.current_projects == ["IRIS", "Building a podcast app"]
    assert profile.boundaries["response_structure"] == "Keep responses concise."
    assert profile.tone == [Tone.CASUAL]
    assert profile.format_preference.value == "paragraphs"


async def test_output_is_found_again():
    await onboard()
    logged = await call("log_output", content="Hallo Team, der Podcast läuft.", context="status/update: mail?")
    assert "logged successfully" in logged
    assert "der Podcast läuft" in await call("get_context", query="podcast")


async def test_privacy_answer_is_respected(iris_data_dir):
    await onboard(privacy={"chosen_option": "no_storage"}, current_focus={"answer": "Secret merger"})

    assert "Not stored" in await call("log_output", content="Secret merger", context="mail")
    assert "Not stored" in await call("update_project_context", project="Secret merger", update="u")
    await call("get_context", query="Secret merger")

    stored = [p for p in iris_data_dir.rglob("*") if p.is_file()]
    assert stored
    assert not [p for p in stored if "Secret merger" in p.read_text(encoding="utf-8")]


async def test_protocol_over_mcp():
    """Through the SDK, as a client does it: it checks types the functions alone do not."""
    from mcp.shared.memory import create_connected_server_and_client_session

    from src.server import app

    async with create_connected_server_and_client_session(app) as client:
        resource = await client.read_resource("iris://protocol")
        prompt = await client.get_prompt("iris-protocol")
    assert "get_context" in resource.contents[0].text
    assert "get_context" in prompt.messages[0].content.text


async def test_blank_project_is_refused():
    await onboard()
    assert "cannot be empty" in await call("update_project_context", project=" ", update="x")
