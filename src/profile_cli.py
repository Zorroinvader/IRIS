"""
Profile Command
===============

`iris-profile`: load a profile that was created somewhere else, or move
everything IRIS knows to another computer.

  iris-profile reload          read the profile again and print the context,
                               for a session that began before the profile existed
  iris-profile learned         what IRIS learned from chats in the Claude app, as JSON
  iris-profile export FILE     write the profile to a file
  iris-profile export --all [FILE]
                               write the whole context: profile, projects, open items,
                               summaries, learned habits, stored texts
  iris-profile import PATH     take over an exported file, or the profile of an .iris folder

A profile belongs to a user ID made from the system user name, so a file
copied from another computer is not found until it is imported.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from src.profile import ProfileStore, UserProfile, allows_content_storage, format_profile_for_llm
from src.session import on_start
from src.tools.project_context import update_profile_projects
from src.transfer import FORMAT, Bundle, collect, merge, write_bundle
from src.utils import get_iris_root, get_user_id, utc_now, write_atomic


class ProfileError(Exception):
    """Something the user has to decide or correct."""


def read_profile(path: Path) -> UserProfile:
    """Read a profile from its file, or from an .iris folder that holds one."""
    path = path.expanduser()
    if path.is_dir():
        found = sorted(
            file for folder in (path, path / "data" / "profiles", path / ".iris" / "data" / "profiles")
            for file in folder.glob("*.json") if is_profile(file)
        )
        if len(found) != 1:
            names = "".join(f"\n- {file}" for file in found)
            raise ProfileError(f"{len(found)} profiles in {path}, name one file{names}")
        path = found[0]
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        # Every field has a default, so any JSON object would pass as a profile
        if not isinstance(data, dict) or not {"language", "tone", "boundaries"} <= data.keys():
            raise ProfileError(f"Not an IRIS profile: {path}")
        return UserProfile.model_validate(data)
    except OSError as e:
        raise ProfileError(f"Cannot read {path}: {e.strerror}") from e
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as e:
        raise ProfileError(f"Not an IRIS profile: {path}") from e


def is_profile(path: Path) -> bool:
    try:
        return bool(read_profile(path))
    except ProfileError:
        return False


async def import_profile(source: Path, replace: bool) -> str:
    """Save a profile as the current user's own. A replaced one is kept as a backup."""
    store, user_id = ProfileStore(), get_user_id()
    imported = read_profile(source).model_copy(update={"id": user_id})
    note = ""
    async with store.lock(user_id):
        path = store.data_dir / f"{user_id}.json"
        if path.exists():
            if not replace:
                raise ProfileError(
                    "There is already a profile. Nothing was changed.\n"
                    "To replace it (a backup is kept), run the import again with --replace.\n\n"
                    f"The profile to import:\n{format_profile_for_llm(imported)}"
                )
            backup = path.with_name(f"{path.name}.{utc_now():%Y%m%d-%H%M%S-%f}.bak")
            write_atomic(backup, path.read_text(encoding="utf-8"))
            note = f" Backup of the old one: {backup}"
        await store.save(imported)
    return f"Profile imported.{note}"


def read_bundle(path: Path) -> Optional[Bundle]:
    """The whole context from an exported file, None if it is something else."""
    try:
        data = json.loads(path.expanduser().read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None  # read_profile says what is wrong
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return None
    try:
        return Bundle.model_validate(data)
    except ValidationError as e:
        where = ".".join(map(str, e.errors()[0]["loc"]))
        raise ProfileError(
            f"{path} is damaged or from another IRIS version ({where}). Nothing was changed."
        ) from e


async def import_bundle(bundle: Bundle, keep: bool, replace: bool) -> str:
    """Merge the whole context into this computer's. Nothing here is deleted."""
    store, user_id = ProfileStore(), get_user_id()
    notes = []
    async with store.lock(user_id):
        own = await store.read(user_id)
        if own and not (keep or replace):
            raise ProfileError(
                "There is already a profile. Nothing was changed.\n"
                "Projects, summaries and habits are added to the existing ones in any case (a backup is kept). "
                "Choose the profile:\n"
                "- --keep: the one of this computer stays\n"
                "- --replace: the one of the file is used\n\n"
                f"The file contains: {bundle.describe()}\n"
                f"The profile in the file:\n{format_profile_for_llm(bundle.profile)}"
            )
        if own:
            backup = get_iris_root() / "backups" / context_name()
            backup.parent.mkdir(mode=0o700, exist_ok=True)
            write_bundle(await collect(user_id, own), backup)
            notes.append(f"Backup of everything before: {backup}")
        if own and keep:
            profile = own
        else:
            profile = bundle.profile.model_copy(update={"id": user_id})
            await store.save(profile)
    if not allows_content_storage(profile):
        return "\n".join(["Only the profile was imported: its privacy setting does not allow more.", *notes])
    await merge(user_id, bundle)
    await update_profile_projects(user_id)
    return "\n".join([f"Imported: {bundle.describe()}", *notes])


def context_name() -> str:
    return f"iris-context-{utc_now():%Y%m%d-%H%M%S-%f}.json"


async def export_context(target: Path) -> str:
    """Write everything into one file."""
    user_id = get_user_id()
    profile = await ProfileStore().read(user_id)
    if profile is None:
        raise ProfileError("There is no profile to export.")
    target = target.expanduser()
    if target.is_dir():
        target = target / context_name()
    bundle = await collect(user_id, profile)
    try:
        write_bundle(bundle, target)
    except FileExistsError as e:
        raise ProfileError(f"{target} already exists. Nothing was written.") from e
    return (
        f"Written to {target}\n{bundle.describe()}\n"
        "The file is not encrypted and holds private notes: move it directly and delete it afterwards.\n"
        f'On the other computer: iris-profile import "{target.name}"'
    )


async def export_profile(target: Path) -> str:
    profile = await ProfileStore().read(get_user_id())
    if profile is None:
        raise ProfileError("There is no profile to export.")
    target = target.expanduser()
    if target.is_dir():
        target = target / "iris-profile.json"
    if target.exists():
        raise ProfileError(f"{target} already exists. Nothing was written.")
    write_atomic(target, json.dumps(profile.model_dump(mode="json"), indent=2, ensure_ascii=False))
    return f"Profile written to {target}"


async def reload_profile(session_id: Optional[str]) -> str:
    """The context a new session would start with."""
    store = ProfileStore()
    if not await store.exists(get_user_id()):
        others = [f for f in sorted(store.data_dir.glob("*.json")) if is_profile(f)]
        if others:
            names = "".join(f'\n- iris-profile import "{file}"' for file in others)
            raise ProfileError(f"No profile for this user, but profiles of others are here. Import one:{names}")
        raise ProfileError(
            f"No profile in {get_iris_root()}. Run the onboarding (/startIris), or import a profile "
            "from another computer: there `iris-profile export FILE`, here `iris-profile import FILE`."
        )
    return await on_start({"cwd": os.getcwd(), "session_id": session_id})


async def show_learned() -> str:
    """What the chat notes taught IRIS, for the profile pane. Nothing if storing is off."""
    from src.memory.chats import learned_from_chats
    from src.memory.convictions import import_convictions

    profile = await ProfileStore().read(get_user_id())
    if profile is None or not allows_content_storage(profile):
        return json.dumps({"read": 0, "total": 0, "learned": [], "convictions": []})
    for name, reason in import_convictions(get_user_id()).items():
        print(f"not usable: {name}: {reason}", file=sys.stderr)
    return json.dumps(learned_from_chats(get_user_id()), ensure_ascii=False)


async def run(arguments: argparse.Namespace) -> str:
    session_id = os.getenv("CLAUDE_CODE_SESSION_ID")
    if arguments.command == "learned":
        return await show_learned()
    if arguments.command == "export":
        return await (export_context if arguments.all else export_profile)(arguments.file)
    if arguments.command == "import":
        bundle = read_bundle(arguments.path)
        if bundle:
            done = await import_bundle(bundle, arguments.keep, arguments.replace)
        elif arguments.keep:
            raise ProfileError("--keep is only for a file of `iris-profile export --all`. Nothing was changed.")
        else:
            done = await import_profile(arguments.path, arguments.replace)
        return f"{done}\n\n{await reload_profile(session_id)}"
    return await reload_profile(session_id)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="iris-profile", description="Load a profile created somewhere else")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("reload", help="read the profile again and print the context")
    commands.add_parser("learned", help="what IRIS learned from chats in the Claude app, as JSON")
    export = commands.add_parser("export", help="write the profile or the whole context to a file")
    export.add_argument("--all", action="store_true", help="also projects, summaries, habits, and stored texts")
    export.add_argument("file", type=Path, nargs="?", default=Path("."), help="new file or folder, default: here")
    importer = commands.add_parser("import", help="take over an exported file, or the profile of an .iris folder")
    importer.add_argument("path", type=Path)
    choice = importer.add_mutually_exclusive_group()
    choice.add_argument("--replace", action="store_true", help="replace the existing profile, keeping a backup")
    choice.add_argument("--keep", action="store_true", help="whole context: keep the existing profile, add the rest")
    try:
        print(asyncio.run(run(parser.parse_args())))
    except (ProfileError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
