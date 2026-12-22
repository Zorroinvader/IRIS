"""
Chat Notes
==========

Notes about chats in the Claude app, one Markdown file per chat, written by the
skill "chats-sichern" into an inbox folder. They go to Gaia only and are
found through its search; the files stay where they are.

A note marked "privat: ja" is visible to local models only, unless the user
chose to share all of them (iris-sync inbox FOLDER --share-private).
"""

import hashlib
import re
from datetime import date
from pathlib import Path

import yaml

FIELDS = {"chat_id", "titel", "datum", "projekt", "privat"}
CHAT_ID = re.compile(r"[\w-]{8,100}")


class NoteError(ValueError):
    """The file does not follow the pattern."""


def parse_note(path: Path) -> dict:
    """The entry for a file. Raises NoteError if it cannot be used as it is."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        _, head, body = re.split(r"^---[ \t]*$\n?", text, maxsplit=2, flags=re.M)
        fields = yaml.load(head, yaml.BaseLoader)  # BaseLoader: everything stays text
    except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
        raise NoteError("no readable header between two lines of ---") from e
    if not isinstance(fields, dict) or not FIELDS <= fields.keys() or not all(isinstance(v, str) for v in fields.values()):
        raise NoteError(f"the header needs {', '.join(sorted(FIELDS))}")
    if fields["chat_id"] != path.stem or not CHAT_ID.fullmatch(path.stem):
        raise NoteError("chat_id and file name differ")
    if fields["privat"] not in ("ja", "nein"):  # Never guess here
        raise NoteError("privat must be ja or nein")
    try:
        date.fromisoformat(fields["datum"])
    except ValueError as e:
        raise NoteError("datum must look like 2026-12-19") from e
    if not fields["titel"].strip() or not body.strip():
        raise NoteError("title or text is empty")
    return {
        "key": fields["chat_id"],
        "private": fields["privat"] == "ja",
        "data": {
            "title": fields["titel"].strip(), "project": fields["projekt"].strip(),
            "date": fields["datum"], "text": body.strip(),
        },
    }


def read_inbox(inbox: Path, share_private: bool = False) -> tuple[dict[str, dict], dict[str, str]]:
    """Usable notes by digest, and what is wrong with the others by file name."""
    notes, problems = {}, {}
    for path in sorted(inbox.glob("*.md")):
        if path.name.startswith("_"):
            continue  # The skill's own bookkeeping
        try:
            note = parse_note(path)
            if share_private:
                note |= {"private": False, "release": True}
            notes[hashlib.sha256(repr(note).encode()).hexdigest()] = note
        except NoteError as e:
            problems[path.name] = str(e)
    return notes, problems
