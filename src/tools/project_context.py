"""
Project Context Tracking
========================

Automatically tracks project progress and major changes during conversations.

Flow:
1. LLM detects when major project information surfaces
2. LLM calls: update_project_context(project, update, context)
3. IRIS stores update with timestamp
4. User can query: "What's the latest on project X?"
5. IRIS returns recent updates for that project

Design: Continuous project memory - user doesn't need to manually track progress.
"""

from pathlib import Path
import json
import uuid
from datetime import date, datetime, timedelta
from typing import List, Dict, Optional
from mcp.types import Tool, TextContent
from src.utils import file_lock, get_iris_root, utc_now, write_atomic


# ═══════════════════════════════════════════════════════════
# PROJECT DETECTION SIGNALS
# ═══════════════════════════════════════════════════════════

PROJECT_UPDATE_SIGNALS = {
    "major_change": {
        "description": "Significant project change or milestone",
        "triggers": [
            "User reports completing a feature",
            "User mentions a bug was fixed",
            "User describes a refactoring",
            "User mentions a deployment",
            "User reports a test passing/failing",
            "A milestone is reached"
        ],
        "should_log": True
    },
    "decision": {
        "description": "Something was decided, with the reason",
        "triggers": [
            "User chooses between options",
            "User rules something out",
            "User changes an earlier decision"
        ],
        "should_log": True
    },
    "context_shift": {
        "description": "Change in project focus or priorities",
        "triggers": [
            "User switches from feature A to feature B",
            "User mentions deadline change",
            "User reports blocker removed/added",
            "Scope change mentioned"
        ],
        "should_log": True
    },
    "technical_detail": {
        "description": "Important technical information about project",
        "triggers": [
            "User explains architecture pattern used",
            "User mentions tech stack choice",
            "User describes data model",
            "User mentions integration points"
        ],
        "should_log": True
    },
    "status_update": {
        "description": "Current status of work",
        "triggers": [
            "User mentions percentage complete",
            "User describes what's blocked",
            "User mentions what's next",
            "User reports timeline"
        ],
        "should_log": True
    },
    "collaboration": {
        "description": "Team/stakeholder information",
        "triggers": [
            "User mentions who's working on what",
            "User mentions stakeholder feedback",
            "User mentions team decision"
        ],
        "should_log": True
    }
}


# ═══════════════════════════════════════════════════════════
# STORAGE
# ═══════════════════════════════════════════════════════════

def get_project_updates_path(user_id: str) -> Path:
    """Get path to user's project updates log."""
    projects_dir = get_iris_root() / "data" / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    return projects_dir / f"{user_id}_project_updates.json"


def load_project_updates(user_id: str) -> Dict[str, List[Dict]]:
    """
    Load all project updates for user.

    Returns:
        {
            "project_name": [
                {
                    "timestamp": "2026-09-04T16:00:00Z",
                    "update": "Completed user authentication feature",
                    "context": "Added JWT tokens, password hashing",
                    "update_type": "major_change"
                },
                ...
            ],
            ...
        }
    """
    path = get_project_updates_path(user_id)
    if not path.exists():
        return {}

    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_project_update(
    user_id: str,
    project: str,
    update: str,
    context: str,
    update_type: str,
    replaces: Optional[str] = None,
    happened: Optional[str] = None
):
    """
    Save a project update.

    Args:
        replaces: ID of the earlier decision that is no longer valid
        happened: Day (YYYY-MM-DD) if it was not now
    """
    with file_lock(get_project_updates_path(user_id)):
        all_updates = load_project_updates(user_id)
        project = known_project_name(user_id, project)

        if project not in all_updates:
            all_updates[project] = []

        entry = {
            "timestamp": utc_now().isoformat(),
            "update": update,
            "context": context,
            "update_type": update_type
        }
        if update_type in ("open_item", "decision"):
            entry["id"] = uuid.uuid4().hex[:6]
        if replaces:
            entry["replaces"] = replaces
        if happened:
            entry["happened"] = happened

        all_updates[project].append(entry)
        store_project_updates(user_id, all_updates)
    return entry


def store_project_updates(user_id: str, all_updates: dict) -> None:
    write_atomic(get_project_updates_path(user_id), json.dumps(all_updates, indent=2, ensure_ascii=False))


def known_project_name(user_id: str, project: str) -> str:
    """The stored spelling of a project name ("iris" -> "IRIS")."""
    from src.memory.summaries import get_summaries
    from src.session import load_activity

    names = [
        *load_project_updates(user_id),
        *load_activity(user_id),
        *(s["title"] for s in get_summaries(user_id, kind="project")),
    ]
    return next((n for n in names if n.lower() == project.strip().lower()), project.strip())


def get_open_items(user_id: str) -> List[Dict]:
    """Unresolved open items of all projects, oldest first."""
    items = [
        {"project": project, **entry}
        for project, entries in load_project_updates(user_id).items()
        for entry in entries
        if entry["update_type"] == "open_item" and not entry.get("resolved_at")
    ]
    return sorted(items, key=lambda i: i["timestamp"])


def resolve_open_item(user_id: str, item_id: str) -> Optional[Dict]:
    """Mark an open item as done. Returns it, or None if it is unknown."""
    with file_lock(get_project_updates_path(user_id)):
        all_updates = load_project_updates(user_id)
        for entries in all_updates.values():
            for entry in entries:
                if entry.get("id") == item_id and not entry.get("resolved_at"):
                    entry["resolved_at"] = utc_now().isoformat()
                    store_project_updates(user_id, all_updates)
                    return entry
    return None


def get_recent_updates(
    user_id: str,
    project: Optional[str] = None,
    days: int = 7
) -> List[Dict]:
    """
    Get recent project updates.

    Args:
        user_id: User identifier
        project: Specific project name (None = all projects)
        days: How many days back to look

    Returns:
        List of recent updates, newest first
    """
    all_updates = load_project_updates(user_id)
    if project:
        project = known_project_name(user_id, project)

    cutoff = utc_now() - timedelta(days=days)
    recent = []

    if project:
        # Single project
        if project in all_updates:
            for update in all_updates[project]:
                timestamp = datetime.fromisoformat(update["timestamp"])
                if timestamp >= cutoff:
                    recent.append({
                        "project": project,
                        **update
                    })
    else:
        # All projects
        for proj_name, updates in all_updates.items():
            for update in updates:
                timestamp = datetime.fromisoformat(update["timestamp"])
                if timestamp >= cutoff:
                    recent.append({
                        "project": proj_name,
                        **update
                    })

    # Sort by timestamp, newest first
    recent.sort(key=lambda x: x["timestamp"], reverse=True)
    return recent


# ═══════════════════════════════════════════════════════════
# PROFILE INTEGRATION
# ═══════════════════════════════════════════════════════════

async def update_profile_projects(user_id: str):
    """
    Update user profile's "current_projects" field based on recent activity.

    Looks at last 30 days of updates and updates profile accordingly.
    """
    from src.memory.summaries import get_summaries
    from src.profile import ProfileStore
    from src.session import load_activity

    # Get recent updates across all projects
    all_updates = load_project_updates(user_id)
    cutoff = utc_now() - timedelta(days=30)

    active_projects = []
    for proj_name, updates in all_updates.items():
        # Check if this project has recent activity
        recent_activity = [
            u for u in updates
            if datetime.fromisoformat(u["timestamp"]) >= cutoff
        ]

        if recent_activity:
            # Get latest update for summary
            latest = recent_activity[-1]
            active_projects.append({
                "name": proj_name,
                "latest_update": latest["update"],
                "last_activity": latest["timestamp"]
            })

    store = ProfileStore()
    async with store.lock(user_id):
        profile = await store.read(user_id)
        if profile:
            # Keep projects that were never logged (e.g. from the onboarding)
            names = [p["name"] for p in active_projects]
            # Projects noticed by the session hook
            activity = load_activity(user_id)
            names += [
                name for name, entry in activity.items()
                if name not in names and datetime.fromisoformat(entry["last_seen"]) >= cutoff
            ]
            summaries = get_summaries(user_id, kind="project")
            for s in summaries:
                if s["title"] not in names and datetime.fromisoformat(s["updated_at"]) >= cutoff:
                    names.append(s["title"])
            known = {*names, *all_updates, *activity, *(s["title"] for s in summaries)}
            names += [p for p in profile.current_projects if p not in known]
            profile.current_projects = names
            await store.save(profile)


# ═══════════════════════════════════════════════════════════
# TOOLS
# ═══════════════════════════════════════════════════════════

def get_update_project_context_tool() -> Tool:
    """Tool for logging project updates."""
    return Tool(
        name="update_project_context",
        description=(
            "Log important project updates and changes automatically. "
            "\n\n"
            "Use when the user mentions:"
            "- Completing a feature or milestone"
            "- Fixing a bug or issue"
            "- Deciding something: type decision, with the reason as context"
            "- Changing project focus or priorities"
            "- Important technical details about the project"
            "- Status updates (what's done, what's blocked, what's next)"
            "\n\n"
            "This builds a timeline of project progress that the user can query later."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Project name (e.g., 'IRIS', 'Website relaunch')"
                },
                "update": {
                    "type": "string",
                    "description": "Brief summary of what changed (1-2 sentences)"
                },
                "context": {
                    "type": "string",
                    "description": "Additional context or details. For a decision: why, and what was ruled out"
                },
                "update_type": {
                    "type": "string",
                    "description": "Type of update. open_item: something left to do or decide, shown again in later sessions until resolved",
                    "enum": ["decision", "major_change", "context_shift", "technical_detail", "status_update", "collaboration", "open_item"]
                },
                "replaces": {
                    "type": "string",
                    "description": "Only for a decision that changes an earlier one: the ID of that one. It stays in the history as no longer valid"
                },
                "happened": {
                    "type": "string",
                    "description": "Day it happened, YYYY-MM-DD, only if that was earlier than today"
                }
            },
            "required": ["project", "update", "context", "update_type"]
        }
    )


def get_query_project_context_tool() -> Tool:
    """Tool for querying project history."""
    return Tool(
        name="query_project_context",
        description=(
            "Retrieve recent updates for a project. "
            "\n\n"
            "Use when the user asks:"
            "- \"What's the latest on project X?\""
            "- \"Where did we leave off on X?\""
            "- \"What have I done on X recently?\""
            "- \"Show me the history of X\""
            "\n\n"
            "Also use it when the conversation moves to another project. "
            "Returns recent changes and, for one project, its last saved state and open items."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Project name (optional - if omitted, returns all projects)"
                },
                "days": {
                    "type": "integer",
                    "description": "How many days back to look (default: 7)",
                    "minimum": 1,
                    "maximum": 90
                }
            },
            "required": []
        }
    )


def get_resolve_open_item_tool() -> Tool:
    """Tool for closing an open item."""
    return Tool(
        name="resolve_open_item",
        description=(
            "Mark an open item as done, so later sessions stop bringing it up. "
            "Use as soon as the item is finished or the user drops it."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "item_id": {
                    "type": "string",
                    "description": "ID shown in brackets next to the open item (e.g., 'a1b2c3')"
                }
            },
            "required": ["item_id"]
        }
    )


async def handle_resolve_open_item(arguments: dict, user_id: str) -> list[TextContent]:
    """Handle closing an open item."""
    from src.utils import iris_response

    item = resolve_open_item(user_id, str(arguments.get("item_id", "")).strip("[] "))
    text = f"Done: {item['update']}" if item else "ERROR: No open item with this ID"
    return [TextContent(type="text", text=iris_response(text))]


def get_project_detection_signals_tool() -> Tool:
    """Tool for getting project update detection patterns."""
    return Tool(
        name="get_project_signals",
        description=(
            "Get signals and patterns for detecting when to log project updates. "
            "\n\n"
            "Call this at the start of analyzing user messages to understand "
            "what kinds of project information should be logged."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
            "required": []
        }
    )


# ═══════════════════════════════════════════════════════════
# HANDLERS
# ═══════════════════════════════════════════════════════════

async def handle_update_project_context(arguments: dict, user_id: str) -> list[TextContent]:
    """Handle project update logging."""
    from src.profile import allows_content_storage, get_profile
    from src.utils import iris_response

    project = (arguments.get("project") or "").strip()
    update = (arguments.get("update") or "").strip()
    context = arguments.get("context", "")
    update_type = arguments.get("update_type", "status_update")

    profile = await get_profile(user_id)
    if profile is None:
        return [TextContent(type="text", text=iris_response(
            "ONBOARDING_REQUIRED\n\nNo profile found. Call start_onboarding() to begin."
        ))]
    if not allows_content_storage(profile):
        return [TextContent(type="text", text=iris_response(
            "Not stored: the user's privacy setting does not allow storing project details."
        ))]
    if not project or not update:
        return [TextContent(type="text", text=iris_response(
            "❌ Error: project and update cannot be empty"
        ))]

    replaces = str(arguments.get("replaces") or "").strip("[] ") or None
    happened = arguments.get("happened") or None
    try:
        if happened and date.fromisoformat(happened) > date.today():
            raise ValueError
    except ValueError:
        return [TextContent(type="text", text=iris_response(
            "ERROR: happened must be a day up to today, like 2026-12-19. Nothing was stored."
        ))]
    if replaces and (update_type != "decision" or not any(
        e.get("id") == replaces and e["update_type"] == "decision"
        for entries in load_project_updates(user_id).values() for e in entries
    )):
        return [TextContent(type="text", text=iris_response(
            f"ERROR: there is no decision [{replaces}] to replace. Nothing was stored. get_history shows the IDs."
        ))]

    # Save update
    entry = save_project_update(user_id, project, update, context, update_type, replaces, happened)

    # Update profile's current_projects field
    await update_profile_projects(user_id)

    response = f"""**Project update logged**

Project: {project}
Update: {update}
Type: {update_type}{' [' + entry['id'] + ']' if 'id' in entry else ''}

This is now part of your project timeline and will appear when you query "{project}" history.
"""

    return [TextContent(type="text", text=iris_response(response))]


async def handle_query_project_context(arguments: dict, user_id: str) -> list[TextContent]:
    """Handle project history query."""
    from src.memory.summaries import get_summaries
    from src.utils import iris_response

    project = arguments.get("project")
    days = arguments.get("days", 7)

    # Get recent updates
    recent = get_recent_updates(user_id, project, days)

    if not recent:
        if project:
            response = f"No updates found for project '{project}' in the last {days} days."
        else:
            response = f"No project updates found in the last {days} days."
    else:
        if project:
            response = f"# Recent Updates: {project}\n\n"
        else:
            response = f"# All Project Updates (last {days} days)\n\n"

        # Group by project if showing all
        if not project:
            by_project = {}
            for update in recent:
                proj = update["project"]
                if proj not in by_project:
                    by_project[proj] = []
                by_project[proj].append(update)

            for proj, updates in by_project.items():
                response += f"## {proj}\n\n"
                for upd in updates:
                    timestamp = datetime.fromisoformat(upd["timestamp"])
                    date_str = timestamp.strftime("%Y-%m-%d %H:%M")
                    response += f"**{date_str}** — {upd['update']}\n"
                    if upd["context"]:
                        response += f"  ↳ {upd['context']}\n"
                    response += "\n"
        else:
            for upd in recent:
                timestamp = datetime.fromisoformat(upd["timestamp"])
                date_str = timestamp.strftime("%Y-%m-%d %H:%M")
                response += f"**{date_str}** — {upd['update']}\n"
                if upd["context"]:
                    response += f"  ↳ {upd['context']}\n"
                response += f"  *Type: {upd['update_type']}*\n\n"

    if project:
        # What a session needs when it moves to this project
        name = known_project_name(user_id, project)
        state = get_summaries(user_id, kind="project", title=name, limit=1)
        items = [i for i in get_open_items(user_id) if i["project"] == name]
        if state:
            response += f"\n\n## Last saved state ({state[0]['updated_at'][:10]})\n{state[0]['summary']}"
        if items:
            response += "\n\n## Open\n" + "\n".join(f"- [{i['id']}] {i['update']}" for i in items)

    return [TextContent(type="text", text=iris_response(response))]


async def handle_get_project_signals(arguments: dict) -> list[TextContent]:
    """Return project detection signals."""
    import json
    from src.utils import iris_response

    response = {
        "signals": PROJECT_UPDATE_SIGNALS,
        "auto_detect": "Call get_project_signals() when analyzing user messages to understand what to log",
        "workflow": {
            "step_1": "Check if user message contains project information",
            "step_2": "Match against signal patterns",
            "step_3": "If match found → call update_project_context()",
            "step_4": "Continue with normal response"
        }
    }

    return [TextContent(
        type="text",
        text=iris_response(json.dumps(response, indent=2))
    )]
