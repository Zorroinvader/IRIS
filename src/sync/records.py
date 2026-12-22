"""
Shared Entries
==============

Everything `iris-profile export --all` would write (src/transfer.py), cut into
single entries, so that only changes travel. What arrives is merged with the
import of that module. Added here is what a lasting sync needs beyond it:
the profile merges field by field, and what is forgotten stays forgotten.
"""

import asyncio
import hashlib
import json
from pathlib import Path

from src.memory.habits import Habit, get_habits_path, load_habits, store_habits
from src.session import latest
from src.profile import ProfileStore, UserProfile, allows_content_storage
from src.transfer import Bundle, collect, move_path
from src.transfer import merge as merge_bundle
from src.utils import file_lock, get_user_id

KINDS = ("profile", "summary", "update", "output", "habit", "activity", "feedback")
PROFILE_FIELDS = ("language", "tone", "format_preference", "boundaries", "confidence")
DELETED = {"deleted": True}  # Stands for a forgotten habit, so that it is forgotten everywhere
MISSING = object()

Entry = tuple[str, str]  # kind, key


def digest(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


# ═══════════════════════════════════════════════════════════
# READING
# ═══════════════════════════════════════════════════════════

def content_allowed() -> bool:
    """Whether contents may be stored here. Without a profile yet: the first sync brings it."""
    profile = asyncio.run(ProfileStore().read(get_user_id()))
    return profile is None or allows_content_storage(profile)


def has_habits_file() -> bool:
    return get_habits_path(get_user_id()).exists()


def read_all() -> dict[Entry, dict]:
    """Everything on this device that is shared."""
    user_id, found = get_user_id(), {}
    profile = asyncio.run(ProfileStore().read(user_id))
    if profile:
        fields = profile.model_dump(mode="json")
        found["profile", "profile"] = {name: fields[name] for name in (*PROFILE_FIELDS, "updated_at")}
        if not allows_content_storage(profile):
            return found

    data = asyncio.run(collect(user_id, profile or UserProfile(id=user_id))).model_dump(mode="json")
    for summary in data["summaries"]:
        key = digest(summary["session_id"], summary["kind"], summary["title"].lower())
        found["summary", key] = summary
    for project, updates in data["projects"].items():
        for update in updates:
            key = digest(project.casefold(), update["timestamp"], update["update"])
            found["update", key] = {"project": project, **update}
    for output in data["outputs"]:
        del output["embedding"]  # Gaia makes its own
        found["output", digest(output["created_at"], output["content"])] = output
    for habit in data["habits"]:
        found["habit", habit_key(habit)] = habit
    for name, project in data["activity"].items():
        # A running session is not a state to continue from yet
        sessions = [session for session in project["sessions"] if session.get("ended_at")]
        if not sessions:
            continue
        entry = {**project, "project": name, "home": data["home"], "sessions": sessions}
        if other := found.get(("activity", digest(name.casefold()))):
            # Two folders whose names differ only in case are one entry on Gaia
            newer = max(other, entry, key=lambda e: e["last_seen"])
            entry = {**newer, "sessions": latest([*{s["id"]: s for s in [*other["sessions"], *sessions]}.values()])}
        found["activity", digest(name.casefold())] = entry
    for file, entries in data["feedback"].items():
        for entry in entries:
            key = digest(file, json.dumps(entry, sort_keys=True))
            found["feedback", key] = {"file": file, "entry": entry}
    return found


def habit_key(habit: dict) -> str:
    """The same habit learned on two devices is one entry."""
    return digest(habit["aspect"], habit["text"].casefold())


def same(kind: str, a: dict | None, b: dict | None) -> bool:
    """Whether two versions mean the same."""
    def core(data):
        if data is None or data == DELETED:
            return None
        if kind == "profile":  # Saved at every session start, mostly unchanged
            return {k: v for k, v in data.items() if k != "updated_at"}
        if kind == "update":  # Devices may spell a project differently
            return {**data, "project": data["project"].casefold()}
        if kind == "activity":  # Each device has its own folders
            return data["last_seen"], data["sessions"]
        return data
    return core(a) == core(b)


# ═══════════════════════════════════════════════════════════
# WRITING
# ═══════════════════════════════════════════════════════════

def write_contents(entries: list[tuple[str, dict]]) -> None:
    """Merge entries from Gaia into this device, as an import does."""
    parts = {"activity": {}, "projects": {}, "summaries": [], "outputs": [], "feedback": {}}
    for kind, data in entries:
        if kind == "activity":
            data = {**data, "path": move_path(data["path"], data["home"])}
            parts["activity"][data.pop("project")] = {k: v for k, v in data.items() if k != "home"}
        elif kind == "update":
            parts["projects"].setdefault(data["project"], []).append({k: v for k, v in data.items() if k != "project"})
        elif kind == "feedback":
            parts["feedback"].setdefault(data["file"], []).append(data["entry"])
        else:
            parts[{"summary": "summaries", "output": "outputs"}[kind]].append(data)
    user_id = get_user_id()
    bundle = Bundle.model_validate({"home": str(Path.home()), "profile": UserProfile(id=user_id), **parts})
    asyncio.run(merge_bundle(user_id, bundle))


def write_profile(base: dict | None, theirs: dict) -> None:
    async def save() -> None:
        store, user_id = ProfileStore(), get_user_id()
        async with store.lock(user_id):
            profile = await store.read(user_id)
            fields = profile.model_dump(mode="json") if profile else {"id": str(user_id)}
            merged = merge_profiles(base, fields, theirs) if profile else theirs
            await store.save(UserProfile(**{**fields, **{n: merged[n] for n in PROFILE_FIELDS if n in merged}}))

    asyncio.run(save())


def write_habit(key: str, base: dict | None, theirs: dict) -> None:
    user_id = get_user_id()
    with file_lock(get_habits_path(user_id)):
        habits = load_habits(user_id)
        mine = next((h for h in habits if habit_key(h.model_dump(mode="json")) == key), None)
        current = mine.model_dump(mode="json") if mine else None
        if current is None or same("habit", current, base):
            result = theirs
        else:
            result = merge_habits(base, current, theirs)
        habits = [h for h in habits if h is not mine]
        store_habits(user_id, habits if result == DELETED else [*habits, Habit.model_validate(result)])


# ═══════════════════════════════════════════════════════════
# MERGING
# ═══════════════════════════════════════════════════════════

def merge_profiles(base: dict | None, mine: dict, theirs: dict) -> dict:
    """Changes of both devices count; the newer one if both changed the same."""
    newer_is_mine = (mine.get("updated_at") or "") > (theirs.get("updated_at") or "")

    def pick(old, left, right):
        if left == right or right == old:
            return left
        if left == old:
            return right
        return left if newer_is_mine else right

    base = base or {}
    merged = {
        name: pick(*(data.get(name, MISSING) for data in (base, mine, theirs)))
        for name in PROFILE_FIELDS if name != "boundaries"
    }
    rules = [data.get("boundaries") or {} for data in (base, mine, theirs)]
    merged["boundaries"] = {
        name: rule for name in {**rules[2], **rules[1]}
        if (rule := pick(*(r.get(name, MISSING) for r in rules))) is not MISSING
    }
    return {name: value for name, value in merged.items() if value is not MISSING}


def merge_habits(base: dict | None, mine: dict, theirs: dict) -> dict:
    """Evidence from both devices counts; forgotten on one is forgotten."""
    if DELETED in (mine, theirs):
        return DELETED
    base = base or {}
    merged = dict(max(theirs, mine, key=lambda habit: habit["seen_at"]))
    merged["id"] = theirs["id"]
    for name in ("confirmed_in", "contradicted_in"):
        old, left, right = (set(habit.get(name, [])) for habit in (base, mine, theirs))
        removed = (old - left) | (old - right)  # The user's word outweighs earlier votes
        merged[name] = [s for s in dict.fromkeys([*theirs[name], *mine[name]]) if s not in removed]
    if mine["explicit"] != theirs["explicit"]:
        merged["explicit"] = not base.get("explicit", False)
    return merged
