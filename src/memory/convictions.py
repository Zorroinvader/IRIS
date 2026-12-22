"""
Convictions
===========

The user's convictions, one file each (`_ueberzeugung_NN-name.md`) in the folder
of the chat notes. The user wrote or checked them, so no model reads them: they
are taken over word for word as habits of the aspect cares_about.

- only chats with the user's own or confirmed words count as evidence; what an
  AI made of them does not
- one chat alone stays a candidate, as with every habit
- "privat: ja" is left out, also if the chat notes are shared
- a changed file updates its entry, a deleted one removes it; an entry the user
  had IRIS forget stays forgotten until its file changes
"""

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID

import yaml

from src.memory.habits import CONVICTION, Aspect, Habit, get_habits_path, load_habits, store_habits
from src.utils import file_lock, get_iris_root, write_atomic

PATTERN = "_ueberzeugung_*.md"
FIELDS = {"id", "titel", "relevant_wenn", "privat", "geprueft", "belege_dagegen"}
TEXT = re.compile(r"^\*\*Überzeugung:\*\*[ \t]*(.+)$", re.M)
QUOTE = re.compile(r"^- [^\n]*?„([^“\n]+)“", re.M)
OWN = re.compile(r"^- \d{4}-\d\d-\d\d, ([0-9a-f]{8})[0-9a-f-]* \[(?:O-Ton|bestätigt)\]", re.M)


def _section(body: str, heading: str) -> str:
    return body.partition(f"## {heading}\n")[2].partition("\n## ")[0]


def parse_conviction(text: str) -> Habit | None:
    """The habit for a file, None if it is private. Raises ValueError if the file is not usable."""
    try:
        _, head, body = re.split(r"^---[ \t]*$\n?", text, maxsplit=2, flags=re.M)
        fields = yaml.load(head, yaml.BaseLoader)
    except (ValueError, yaml.YAMLError) as e:
        raise ValueError("no readable header between two lines of ---") from e
    if not isinstance(fields, dict) or not FIELDS <= fields.keys():
        raise ValueError(f"the header needs {', '.join(sorted(FIELDS))}")
    if fields["privat"] not in ("ja", "nein"):  # Never guess here
        raise ValueError("privat must be ja or nein")
    if fields["privat"] == "ja":
        return None
    if not (conviction := TEXT.search(body)):
        raise ValueError("no line **Überzeugung:**")
    quote = QUOTE.search(body.partition("**Meine Worte:**")[2])
    against = OWN.findall(_section(body, "Gegenbelege und Spannungen")) if fields["belege_dagegen"] != "0" else []
    return Habit(
        id=CONVICTION + fields["id"],
        aspect=Aspect.CARES_ABOUT,
        text=f"{fields['titel']}: {conviction[1].strip()}",
        when=fields["relevant_wenn"],
        evidence=f"Claude-App: {quote[1]}"[:240] if quote else "Claude-App",
        confirmed_in=list(dict.fromkeys(OWN.findall(_section(body, "Alle Belege")))),
        contradicted_in=list(dict.fromkeys(against)),
        seen_at=datetime.fromisoformat(fields["geprueft"]),
    )


def _inbox() -> Path | None:
    try:
        folder = json.loads((get_iris_root() / "sync" / "config.json").read_text(encoding="utf-8")).get("inbox")
    except (FileNotFoundError, ValueError):
        return None
    return Path(folder) if folder else None


def import_convictions(user_id: UUID) -> dict[str, str]:
    """Take over new, changed and deleted files. Returns what is wrong with others, by file name."""
    inbox = _inbox()
    files = sorted(inbox.glob(PATTERN)) if inbox else []
    if not files:  # Another device has them, or the folder is away: keep what is known
        return {}
    folder = get_iris_root() / "learned"
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "convictions.json"
    problems: dict[str, str] = {}
    with file_lock(get_habits_path(user_id)):
        try:
            before = json.loads(state_path.read_text(encoding="utf-8"))  # {file name: [digest, id]}
        except (FileNotFoundError, ValueError):
            before = {}
        habits = {h.id: h for h in load_habits(user_id)}
        original = {name: h.model_copy(deep=True) for name, h in habits.items()}
        after = {}
        for path in files:
            try:
                text = path.read_text(encoding="utf-8-sig")
                digest = hashlib.sha256(text.encode()).hexdigest()
                if before.get(path.name, [None])[0] == digest:
                    after[path.name] = before[path.name]
                    continue
                new = parse_conviction(text)
            except (OSError, ValueError) as e:
                problems[path.name] = str(e)
                if path.name in before:
                    after[path.name] = before[path.name]
                continue
            after[path.name] = [digest, new.id if new else None]
            if new and (old := habits.get(new.id)):  # What later conversations showed still counts
                new.confirmed_in = list(dict.fromkeys([*new.confirmed_in, *old.confirmed_in]))
                new.contradicted_in = list(dict.fromkeys([*new.contradicted_in, *old.contradicted_in]))
                new.explicit, new.seen_at = old.explicit, max(new.seen_at, old.seen_at)
            if new:
                habits[new.id] = new
        for gone in {i for _, i in before.values()} - {i for _, i in after.values()}:
            habits.pop(gone, None)
        if habits != original:
            store_habits(user_id, list(habits.values()))
        if after != before:
            write_atomic(state_path, json.dumps(after, indent=2, ensure_ascii=False))
    return problems
