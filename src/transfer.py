"""
Context Transfer
================

Everything IRIS knows about the user as one JSON file, to move it to another
computer: `iris-profile export --all` and `iris-profile import`.

Copying ~/.iris is not enough: files belong to a user ID made from the system
user name, and projects are stored with the folders of the old computer.

Importing merges: what is already there stays, the newer version of an entry
wins, and importing the same file twice changes nothing. One file instead of
an archive, so that a foreign file can never choose where something is written.

Not included: logs, raw onboarding answers (the profile holds their result),
and settings of Claude Code.
"""

import json
import os
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal, Optional
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, NaiveDatetime, field_serializer

from src.memory.habits import Habit, get_habits_path, load_habits, store_habits
from src.memory.summaries import get_summaries, store_summary
from src.profile import UserProfile
from src.session import get_activity_path, latest, load_activity, save_activity
from src.storage.file_store import get_output_store
from src.tools.project_context import (
    get_project_updates_path,
    load_project_updates,
    store_project_updates,
)
from src.utils import file_lock, get_iris_root, utc_now, write_atomic

FORMAT = "iris-context"
VERSION = 1
FEEDBACK_FILES = ("changes", "feedback")


# ═══════════════════════════════════════════════════════════
# FILE FORMAT
# ═══════════════════════════════════════════════════════════

class Stored(BaseModel):
    """An entry as IRIS stores it. Fields of other versions are kept."""

    model_config = {"extra": "allow"}


class Session(Stored):
    id: str
    started_at: NaiveDatetime
    ended_at: Optional[NaiveDatetime] = None

    @field_serializer("started_at", "ended_at")
    def iso(self, value: Optional[datetime]) -> Optional[str]:
        return value and value.isoformat()


class Project(Stored):
    path: str
    last_seen: NaiveDatetime
    sessions: list[Session]

    @field_serializer("last_seen")
    def iso(self, value: datetime) -> str:
        return value.isoformat()


class Update(Stored):
    timestamp: NaiveDatetime
    update: str
    context: str = ""
    update_type: str

    @field_serializer("timestamp")
    def iso(self, value: datetime) -> str:
        return value.isoformat()


class Summary(BaseModel):
    session_id: str
    kind: Literal["project", "general"]
    title: str
    summary: str
    updated_at: NaiveDatetime

    @field_serializer("updated_at")
    def iso(self, value: datetime) -> str:
        return value.isoformat()


class Output(BaseModel):
    content: str
    context: str
    output_type: Optional[str] = None
    created_at: str
    metadata: dict = Field(default_factory=dict)
    # Files from before IRIS dropped its own vectors still carry one: read, then ignored
    embedding: Optional[list[float]] = Field(default=None, min_length=768, max_length=768)


class Bundle(BaseModel):
    """The whole file."""

    format: Literal["iris-context"] = FORMAT
    version: Literal[1] = VERSION
    exported_at: AwareDatetime | NaiveDatetime = Field(default_factory=utc_now)
    home: str
    profile: UserProfile
    activity: dict[str, Project] = Field(default_factory=dict)
    projects: dict[str, list[Update]] = Field(default_factory=dict)
    summaries: list[Summary] = Field(default_factory=list)
    habits: list[Habit] = Field(default_factory=list)
    outputs: list[Output] = Field(default_factory=list)
    feedback: dict[Literal["changes", "feedback"], list[dict]] = Field(default_factory=dict)

    def describe(self) -> str:
        names = {name.casefold() for name in [*self.activity, *self.projects]}
        names |= {s.title.casefold() for s in self.summaries if s.kind == "project"}
        open_items = sum(
            u.update_type == "open_item" and not (u.model_extra or {}).get("resolved_at")
            for updates in self.projects.values() for u in updates
        )
        return (
            f"{len(names)} projects, {open_items} open items, {len(self.summaries)} summaries, "
            f"{len(self.habits)} learned habits, {len(self.outputs)} stored texts"
        )


# ═══════════════════════════════════════════════════════════
# EXPORT
# ═══════════════════════════════════════════════════════════

def _feedback_path(user_id: UUID, name: str) -> Path:
    return get_iris_root() / "data" / "feedback" / f"{user_id}_{name}.json"


def _read_list(path: Path) -> list:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


async def collect(user_id: UUID, profile: UserProfile) -> Bundle:
    """Everything stored for the user."""
    return Bundle.model_validate({
        "home": str(Path.home()),
        "profile": profile,
        "activity": load_activity(user_id),
        "projects": load_project_updates(user_id),
        "summaries": get_summaries(user_id),
        "habits": load_habits(user_id),
        "outputs": [
            {**o, "embedding": None} for o in await get_output_store().list_all(user_id)
        ],
        "feedback": {name: _read_list(_feedback_path(user_id, name)) for name in FEEDBACK_FILES},
    })


def write_bundle(bundle: Bundle, target: Path) -> None:
    """Write a new file that only the user can read. Raises FileExistsError."""
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(bundle.model_dump_json(indent=2))


# ═══════════════════════════════════════════════════════════
# IMPORT
# ═══════════════════════════════════════════════════════════

def _known(name: str, names) -> str:
    """The spelling already used here ("iris" -> "IRIS")."""
    return next((n for n in names if n.casefold() == name.casefold()), name)


def move_path(path: str, old_home: str) -> str:
    """A folder of the old computer, in the home folder of this one."""
    flavour = PureWindowsPath if "\\" in old_home else PurePosixPath
    try:
        return str(Path.home().joinpath(*flavour(path).relative_to(flavour(old_home)).parts))
    except ValueError:
        return path  # Outside of the home folder


def _merge_activity(user_id: UUID, bundle: Bundle) -> None:
    with file_lock(get_activity_path(user_id)):
        activity = load_activity(user_id)
        for name, project in bundle.activity.items():
            incoming = project.model_dump(mode="json", exclude_none=True)
            incoming["path"] = move_path(project.path, bundle.home)
            own = activity.setdefault(_known(name, activity), {**incoming, "sessions": []})
            sessions = {s["id"]: s for s in own["sessions"]}
            for session in incoming["sessions"]:
                # A session goes on: its later state counts
                if (session.get("ended_at") or "") >= (sessions.get(session["id"], {}).get("ended_at") or ""):
                    sessions[session["id"]] = session
            own["sessions"] = latest(list(sessions.values()))
            own["last_seen"] = max(own["last_seen"], incoming["last_seen"])
        save_activity(user_id, activity)


def _merge_projects(user_id: UUID, bundle: Bundle) -> None:
    with file_lock(get_project_updates_path(user_id)):
        stored = load_project_updates(user_id)
        for name, updates in bundle.projects.items():
            own = stored.setdefault(_known(name, stored), [])
            known = {(u["timestamp"], u["update"]): u for u in own}
            for update in updates:
                entry = update.model_dump(mode="json")
                same = known.get((entry["timestamp"], entry["update"]))
                if same is None:
                    own.append(entry)
                elif entry.get("resolved_at"):  # Done on one computer is done
                    same.setdefault("resolved_at", entry["resolved_at"])
            own.sort(key=lambda u: u["timestamp"])
        store_project_updates(user_id, stored)


def _merge_summaries(user_id: UUID, bundle: Bundle) -> None:
    def key(entry: dict) -> tuple:
        return entry["session_id"], entry["kind"], entry["title"].lower()

    own = {key(s): s["updated_at"] for s in get_summaries(user_id)}
    for summary in bundle.summaries:
        entry = summary.model_dump(mode="json")
        if entry["updated_at"] > own.get(key(entry), ""):
            store_summary(user_id, entry)


def _merge_habits(user_id: UUID, bundle: Bundle) -> None:
    with file_lock(get_habits_path(user_id)):
        habits = load_habits(user_id)
        for habit in bundle.habits:
            same = [
                h for h in habits
                if h.id == habit.id or (h.aspect is habit.aspect and h.text.casefold() == habit.text.casefold())
            ]
            # The newer one knows about the latest contradiction
            if all(habit.seen_at > h.seen_at for h in same):
                habits = [h for h in habits if h not in same] + [habit]
        store_habits(user_id, habits)


async def _merge_outputs(user_id: UUID, bundle: Bundle) -> None:
    store = get_output_store()
    known = {(o["created_at"], o["content"]) for o in await store.list_all(user_id)}
    for output in bundle.outputs:
        if (output.created_at, output.content) in known:
            continue
        # Numbers are given anew: both computers counted from 001
        await store.create(user_id, **output.model_dump(exclude={"embedding"}))


def _merge_feedback(user_id: UUID, bundle: Bundle) -> None:
    for name, entries in bundle.feedback.items():
        path = _feedback_path(user_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(path):
            own = _read_list(path)
            new = [e for e in entries if e not in own]
            if new:
                merged = sorted(own + new, key=lambda e: str(e.get("timestamp", "")))
                write_atomic(path, json.dumps(merged, indent=2, ensure_ascii=False))


async def merge(user_id: UUID, bundle: Bundle) -> None:
    """Add everything except the profile to what is stored here."""
    _merge_activity(user_id, bundle)
    _merge_projects(user_id, bundle)
    _merge_summaries(user_id, bundle)
    _merge_habits(user_id, bundle)
    await _merge_outputs(user_id, bundle)
    _merge_feedback(user_id, bundle)
