"""
Observation Tool
================

Lets the LLM report what it noticed about the user's habits, and show or
delete them when the user asks. See src/memory/habits.py.
"""

from mcp.types import TextContent, Tool

from src.memory.habits import (
    MAX_TEXT,
    Action,
    Aspect,
    format_all_habits,
    parse_observations,
    record_observations,
)
from src.tools.session_summary import resolve_session_id
from src.utils import get_user_id, iris_response


def get_record_observations_tool() -> Tool:
    """Tool for learning from the conversation."""
    text = {"type": "string", "maxLength": MAX_TEXT}
    return Tool(
        name="record_observations",
        description=(
            "Record what the user's own messages show about their habits: what they want to see, what they "
            "ask for next, how they answer. IRIS uses a habit once two sessions showed it or the user stated it. "
            "Confirm or contradict a known habit by its id instead of adding it again. "
            "With an empty list it returns all habits with their evidence, e.g. when the user asks what IRIS "
            "learned. Use 'forget' only if the user wants a habit deleted. "
            "Never record opinions, feelings, health, or other sensitive traits."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "observations": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": [a.value for a in Action]},
                            "id": {"type": "string", "description": "Known habit; for all actions but new"},
                            "aspect": {"type": "string", "enum": [a.value for a in Aspect]},
                            "text": {**text, "description": "new: the habit as one general sentence"},
                            "when": {**text, "description": "Kind of task it applies to, empty if always"},
                            "evidence": {**text, "description": "What the user did, in your own words"},
                            "explicit": {"type": "boolean", "description": "true only if the user said it outright"},
                        },
                        "required": ["action"],
                    },
                },
                "session_id": {
                    "type": "string",
                    "description": "Session ID from the IRIS notes, if there is one",
                },
            },
            "required": ["observations"],
        },
    )


async def handle_record_observations(arguments: dict) -> list[TextContent]:
    """Handle learning from the conversation."""
    from src.profile import allows_content_storage, get_profile

    def reply(text: str) -> list[TextContent]:
        return [TextContent(type="text", text=iris_response(text))]

    user_id = get_user_id()
    profile = await get_profile(user_id)
    if profile is None:
        return reply("ONBOARDING_REQUIRED\n\nNo profile found. Call start_onboarding() to begin.")
    if not allows_content_storage(profile):
        return reply("Not stored: the user's privacy setting does not allow storing content.")

    try:
        observations = parse_observations(arguments["observations"])
    except ValueError as e:
        return reply(f"❌ Error: nothing recorded, {e}")
    if not observations:
        return reply(format_all_habits(user_id) or "Nothing learned yet")

    changes = record_observations(user_id, resolve_session_id(arguments), observations)
    return reply(f"Learned: {', '.join(changes) or 'nothing new'}")
