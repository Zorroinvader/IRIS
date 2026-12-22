"""
Session Summary Tool
====================

Lets the LLM save the state of the conversation, as project context or as
general knowledge. See src/memory/summaries.py.
"""

import os
import uuid

from mcp.types import TextContent, Tool

from src.memory.summaries import KINDS, save_summary
from src.utils import get_user_id, iris_response

MAX_SUMMARY = 2000  # Characters

# For clients that do not tell the LLM a session ID: one per server process
_process_session = uuid.uuid4().hex


def resolve_session_id(arguments: dict) -> str:
    """The session a tool call belongs to."""
    return arguments.get("session_id") or os.getenv("CLAUDE_CODE_SESSION_ID") or _process_session


def get_save_session_summary_tool() -> Tool:
    """Tool for saving the state of the session."""
    return Tool(
        name="save_session_summary",
        description=(
            "Save what this conversation worked out, so a later session can go on from it. "
            "Call it before the end of an answer when something worth keeping was done, decided or found out; "
            "the session may be interrupted at any time. "
            "kind 'project': work on a project, also one that only starts now: a new name creates it. "
            "kind 'general': a question or problem that belongs to no project. "
            "Calling it again with the same project or topic replaces this session's earlier summary, "
            "so always write the complete current state. "
            "Explanations, how-tos and solutions are worth keeping, also without any project. "
            "Skip small talk and trivia."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(KINDS)},
                "title": {
                    "type": "string",
                    "description": "project: its name. general: a short topic (e.g., 'ffmpeg: cut video without re-encoding')"
                },
                "summary": {
                    "type": "string",
                    "description": (
                        "2-6 sentences in the user's language. project: goal, what is done, decisions and why, "
                        "next step. general: the question and the answer or solution. No secrets."
                    )
                },
                "session_id": {
                    "type": "string",
                    "description": "Session ID from the IRIS notes, if there is one"
                }
            },
            "required": ["kind", "title", "summary"]
        }
    )


async def handle_save_session_summary(arguments: dict) -> list[TextContent]:
    """Handle saving the state of the session."""
    from src.profile import allows_content_storage, get_profile
    from src.tools.project_context import known_project_name, update_profile_projects

    def reply(text: str) -> list[TextContent]:
        return [TextContent(type="text", text=iris_response(text))]

    user_id = get_user_id()
    profile = await get_profile(user_id)
    if profile is None:
        return reply("ONBOARDING_REQUIRED\n\nNo profile found. Call start_onboarding() to begin.")
    if not allows_content_storage(profile):
        return reply("Not stored: the user's privacy setting does not allow storing content.")

    kind = arguments["kind"]
    title, summary = arguments["title"].strip(), arguments["summary"].strip()
    if not title or not summary:
        return reply("❌ Error: title and summary cannot be empty")
    if len(summary) > MAX_SUMMARY:
        return reply(f"❌ Error: not saved, shorten the summary to {MAX_SUMMARY} characters")

    if kind == "project":
        title = known_project_name(user_id, title)
    save_summary(user_id, resolve_session_id(arguments), kind, title, summary)
    if kind == "project":
        await update_profile_projects(user_id)
    return reply(f"Saved ({kind}): {title}")
