"""
Learned Habits
==============

What IRIS learned about the user from conversations: what they want to see,
what they ask for, and how they answer. The user's LLM observes, IRIS decides
by fixed rules what counts. See docs/learning_from_conversations.md.

Research basis:
- Gao et al. (NeurIPS 2024, arXiv 2404.15269): preferences as readable
  sentences with a context, which the user can view and change
- Zhang et al. (ICLR 2026, arXiv 2510.04618): small entries with counters for
  and against, changed one by one; rewriting everything loses details
- Liu et al. (EMNLP 2025, arXiv 2507.23158): implicit feedback is a noisy
  signal, so one observation alone changes nothing
- Jain et al. (arXiv 2509.12517), OP-Bench (arXiv 2601.13722): profiles make
  LLMs agree too much and overuse memories, so only a few habits are shown
- PersistBench (arXiv 2602.01146): memories of one topic leak into others, so
  a session starts with the topics of the user's tastes, not with the tastes
"""

import json
import re
import unicodedata
import uuid
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from src.utils import file_lock, get_iris_root, utc_now, write_atomic

MIN_SESSIONS = 2  # Sessions that must show a habit, unless the user stated it
MAX_AGE = timedelta(days=120)  # Habits not seen for longer are not used
MAX_SHOWN = 4  # Per aspect
MAX_TASTES = 12  # For a query; a session starts with their topics only
MAX_CONVICTIONS = 3  # For a query, and only those about its topic
MAX_CLOSE = 6  # For a query: of the habits Gaia ordered by meaning, the closest are used
MAX_STORED = 100
MAX_TEXT = 240


CONVICTION = "u-"  # Begins the id of a conviction, see src/memory/convictions.py


class Aspect(str, Enum):
    WANTS_TO_SEE = "wants_to_see"
    ASKS_FOR = "asks_for"
    ANSWERS_LIKE = "answers_like"
    CARES_ABOUT = "cares_about"  # Taste, interests, how they think and decide


class Action(str, Enum):
    NEW = "new"
    CONFIRM = "confirm"
    CONTRADICT = "contradict"
    FORGET = "forget"


class Observation(BaseModel):
    """One thing the LLM noticed in a conversation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    action: Action
    id: Optional[str] = None
    aspect: Optional[Aspect] = None
    text: str = Field(default="", max_length=MAX_TEXT)
    when: str = Field(default="", max_length=MAX_TEXT)
    evidence: str = Field(default="", max_length=MAX_TEXT)
    explicit: bool = False

    @model_validator(mode="after")
    def check_complete(self) -> "Observation":
        if self.action is Action.NEW and not (self.aspect and self.text):
            raise ValueError("a new observation needs aspect and text")
        if self.action is not Action.NEW and not self.id:
            raise ValueError(f"{self.action.value} needs the id of a habit")
        return self


class Habit(BaseModel):
    """Something learned, with the sessions that speak for and against it."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:6])
    aspect: Aspect
    text: str
    when: str = ""
    evidence: str = ""
    explicit: bool = False
    confirmed_in: list[str] = Field(default_factory=list)
    contradicted_in: list[str] = Field(default_factory=list)
    seen_at: datetime = Field(default_factory=utc_now)

    @property
    def is_conviction(self) -> bool:
        return self.id.startswith(CONVICTION)

    @property
    def is_contradicted(self) -> bool:
        return len(self.contradicted_in) >= max(1, len(self.confirmed_in))

    @property
    def is_active(self) -> bool:
        """Whether there is enough evidence to act on it."""
        enough = self.explicit or len(self.confirmed_in) >= MIN_SESSIONS
        return enough and not self.is_contradicted and utc_now() - self.seen_at <= MAX_AGE


# ═══════════════════════════════════════════════════════════
# STORAGE
# ═══════════════════════════════════════════════════════════

def get_habits_path(user_id: UUID) -> Path:
    folder = get_iris_root() / "data" / "habits"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{user_id}.json"


def load_habits(user_id: UUID) -> list[Habit]:
    """All habits, the best supported first."""
    try:
        stored = json.loads(get_habits_path(user_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return sorted(
        (Habit.model_validate(h) for h in stored),
        key=lambda h: (h.is_active, h.explicit, len(h.confirmed_in) - len(h.contradicted_in), h.seen_at),
        reverse=True,
    )


def store_habits(user_id: UUID, habits: list[Habit]) -> None:
    """Over the limit, the habit longest not seen goes first, active ones last."""
    kept = sorted(habits, key=lambda h: (h.is_active, h.seen_at), reverse=True)[:MAX_STORED]
    write_atomic(get_habits_path(user_id), json.dumps(
        [h.model_dump(mode="json") for h in kept], indent=2, ensure_ascii=False
    ))


def _apply(habits: list[Habit], seen: Observation, session_id: str) -> Optional[str]:
    """Apply one observation to the list. Returns what changed, None if nothing did."""
    if seen.action is Action.NEW:
        habit = next(
            (h for h in habits if h.aspect is seen.aspect and h.text.casefold() == seen.text.casefold()), None
        )
        if habit is None:
            habit = Habit(
                aspect=seen.aspect, text=seen.text, when=seen.when, evidence=seen.evidence,
                explicit=seen.explicit, confirmed_in=[session_id],
            )
            habits.append(habit)
            return f"new [{habit.id}]"
    else:
        habit = next((h for h in habits if h.id == seen.id), None)
        if habit is None:
            return None

    if seen.action is Action.FORGET:
        habits.remove(habit)
        return f"forgotten [{habit.id}]"

    before = habit.model_copy(deep=True)
    if seen.action is Action.CONTRADICT:
        # What the user says outright settles it; otherwise one vote per session
        if seen.explicit:
            habit.explicit = False
            habit.confirmed_in = []
        if session_id not in habit.contradicted_in:
            habit.contradicted_in.append(session_id)
    else:
        if seen.explicit:
            habit.explicit = True
            habit.contradicted_in = []
        if session_id not in habit.confirmed_in:
            habit.confirmed_in.append(session_id)
    if habit == before:
        return None
    habit.evidence = seen.evidence or habit.evidence
    habit.seen_at = utc_now()
    return f"{'contradicted' if seen.action is Action.CONTRADICT else 'confirmed'} [{habit.id}]"


def record_observations(user_id: UUID, session_id: str, observations: list[Observation]) -> list[str]:
    """Update the habits one by one. Returns what changed."""
    with file_lock(get_habits_path(user_id)):
        habits = load_habits(user_id)
        changes = [change for o in observations if (change := _apply(habits, o, session_id))]
        if changes:
            store_habits(user_id, habits)
    return changes


# ═══════════════════════════════════════════════════════════
# OUTPUT FOR THE LLM
# ═══════════════════════════════════════════════════════════

HEADINGS = {
    Aspect.WANTS_TO_SEE: "Wants to see",
    Aspect.ASKS_FOR: "Usually asks for next (cover it before they have to ask)",
    Aspect.ANSWERS_LIKE: "How they write and answer (to understand them, not to imitate)",
}


def _line(habit: Habit) -> str:
    return f"- [{habit.id}] {habit.text}" + (f" (when: {habit.when})" if habit.when else "")


def _by_project(user_id: UUID, habits: list[Habit], project: Optional[str]) -> list[Habit]:
    """
    Habits of the current project first, those of other projects not at all.

    Otherwise the wishes for one project would fill the few places in all of them.
    Without a current project, those of any project come last.
    """
    from src.memory.summaries import get_summaries
    from src.tools.project_context import load_project_updates

    names = {s["title"].casefold() for s in get_summaries(user_id, kind="project")}
    names |= {name.casefold() for name in load_project_updates(user_id)}
    current = (project or "").casefold()

    def rank(habit: Habit) -> int:
        about = {name for name in names | {current} if name and re.search(rf"\b{re.escape(name)}\b", habit.when.casefold())}
        if current in about:
            return 0
        return 2 if about else 1

    return sorted((h for h in habits if not current or rank(h) < 2), key=rank)


def stems(text: str) -> set[str]:
    """The beginnings of the words, to compare topics: Duft, Düfte, Duftauswahl."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return {word[:4] for word in re.findall(r"\w{4,}", plain)}


def _about(habits: list[Habit], query: str, order: Optional[list[str]]) -> list[Habit]:
    """
    For a query, the habits about its topic first.

    With Gaia's order by meaning, habits about other topics are left out: a habit for one
    topic shown in another makes the LLM apply it where it does not fit (PersistBench).
    Kept are the closest few, those sharing a word with the query, and those for any
    situation. Without the order, all stay and only words decide what comes first.
    """
    asked = stems(query)
    if order is None:
        return sorted(habits, key=lambda h: len(asked & stems(f"{h.when} {h.text}")), reverse=True)
    place = {habit_id: n for n, habit_id in enumerate(order)}
    ranked = sorted(habits, key=lambda h: place.get(h.id, len(place)))
    close = _closest(ranked, order)
    return [h for h in ranked if h.id in close or not h.when or asked & stems(h.when)]


def _closest(ranked: list[Habit], order: list[str]) -> set[str]:
    """Ids of the closest few. A habit Gaia has not indexed yet is not among them."""
    known = set(order)
    return {h.id for h in [h for h in ranked if h.id in known][:MAX_CLOSE]}


def _format_tastes(tastes: list[Habit], query: Optional[str], order: Optional[list[str]] = None) -> list[str]:
    """For a query the tastes about its topic, see _about. Otherwise only their topics."""
    if not query:
        topics = list(dict.fromkeys(h.when for h in tastes if h.when))[:MAX_TASTES]
        return [f"Their taste and interests are known for: {'; '.join(topics)}. "
                "Call get_context(query) before you advise on one of these."] if topics else []

    asked = stems(query)
    ranked = _about(tastes, query, order)
    close = _closest(ranked, order) if order is not None else set()
    fitting = [h for h in ranked if h.is_conviction and (h.id in close or asked & stems(h.when))][:MAX_CONVICTIONS]
    found = [h for h in ranked if not h.is_conviction or h in fitting][:MAX_TASTES]
    return ["Taste, interests, how they think (ignore what the message is not about):", *map(_line, found)] if found else []


def format_habits(
    user_id: UUID, project: Optional[str] = None, query: Optional[str] = None, order: Optional[list[str]] = None
) -> list[str]:
    """
    The habits to act on, as lines for the context. Empty if there are none.

    order: ids of the habits, the one closest in meaning to the query first, as Gaia
    found them. Without it, habits sharing words with the query come first.
    """
    active = _by_project(user_id, [h for h in load_habits(user_id) if h.is_active], project)
    if not active:
        return []
    lines = [
        "## Learned from earlier conversations",
        "Use a habit only where it fits the message; the message itself always wins. They shape what you "
        "show, never your judgment: do not agree or hold back criticism because of them, and do not mention them.",
    ]
    behaviour = [h for h in active if h.aspect is not Aspect.CARES_ABOUT]
    if query:
        behaviour = _about(behaviour, query, order)
    for aspect, heading in HEADINGS.items():
        found = [h for h in behaviour if h.aspect is aspect][:MAX_SHOWN]
        if found:
            lines += [f"{heading}:", *map(_line, found)]
    return lines + _format_tastes([h for h in active if h.aspect is Aspect.CARES_ABOUT], query, order)


def format_all_habits(user_id: UUID) -> str:
    """Every habit with its evidence, for checking and for the user."""
    lines = []
    for h in load_habits(user_id):
        state = "active" if h.is_active else "contradicted" if h.is_contradicted else "not sure yet"
        lines.append(
            f"{_line(h)} | {h.aspect.value}, {state}, {'stated by the user, ' if h.explicit else ''}"
            f"sessions for/against: {len(h.confirmed_in)}/{len(h.contradicted_in)}"
            + (f" | evidence: {h.evidence}" if h.evidence else "")
        )
    return "\n".join(lines)


def parse_observations(values: object) -> list[Observation]:
    """Raises ValueError with a short message if a value is not usable."""
    if not isinstance(values, list):
        raise ValueError("observations must be a list")
    try:
        return [Observation.model_validate(v) for v in values]
    except ValidationError as e:
        raise ValueError(e.errors()[0]["msg"]) from e
