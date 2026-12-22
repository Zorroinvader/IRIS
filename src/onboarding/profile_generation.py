"""
Generate UserProfile from completed OnboardingSession

Transforms collected evidence into structured UserProfile.
"""

import re
from typing import Optional
from uuid import NAMESPACE_DNS, uuid5

from src.onboarding.schema import OnboardingSession, OnboardingTarget
from src.profile.schema import (
    STORAGE_RULES,
    FormatPreference,
    Tone,
    UserProfile,
    allows_content_storage,
)


# (target, chosen option) -> (boundary category, rule)
OPTION_RULES = {
    ("language", "both"): ("language", "Answer in German or English, depending on context"),
    ("technical_depth", "adaptive"): ("technical_depth", "Match technical detail to the complexity of the question"),
    ("code_documentation_style", "minimal"): ("code_style", "Self-documenting code preferred, minimal comments"),
    ("code_documentation_style", "documented"): ("code_style", "Document code with docstrings and comments"),
    ("code_documentation_style", "adaptive"): ("code_style", "Comment code only where it is complex"),
    ("error_handling_approach", "solution_first"): ("debugging", "Give the most likely cause and fix first"),
    ("error_handling_approach", "debug_process"): ("debugging", "Show the debugging approach step by step"),
    ("communication_formality", "direct"): ("messages", "Write direct, short messages"),
    ("communication_formality", "contextual"): ("messages", "Give context and a polite request in messages"),
    ("communication_formality", "adaptive"): ("messages", "Adapt formality to the audience"),
    ("explanation_depth", "business_focused"): ("stakeholder_explanations", "Explain in business terms: impact, timeline, risk"),
    ("explanation_depth", "technical_detail"): ("stakeholder_explanations", "Include technical detail in explanations"),
    ("explanation_depth", "adaptive"): ("stakeholder_explanations", "Adapt explanation depth to the audience"),
    ("documentation_style", "concise"): ("documentation", "Keep documentation concise and to the point"),
    ("documentation_style", "comprehensive"): ("documentation", "Write comprehensive documentation with examples"),
    ("decision_support_style", "recommendation"): ("decisions", "Give the recommended approach with rationale"),
    ("decision_support_style", "options_with_tradeoffs"): ("decisions", "Show 2-3 options with tradeoffs"),
    ("technical_breadth", "focused"): ("analysis", "Focus on the recommended option"),
    ("technical_breadth", "comprehensive"): ("analysis", "Compare several approaches"),
    ("learning_approach", "example_first"): ("explanation_style", "Start with a concrete example, then the theory"),
    ("learning_approach", "concept_first"): ("explanation_style", "Start with the concept, then the implementation"),
    ("proactivity", "proactive"): ("proactivity", "Point out issues and better approaches proactively"),
    ("proactivity", "reactive"): ("proactivity", "Only answer what's asked, no unsolicited suggestions"),
    **{("privacy", option): ("storage", rule) for option, rule in STORAGE_RULES.items()},
}

# Boundary category for free-text answers to questions with options
FREE_TEXT_CATEGORIES = {target: category for (target, _), (category, _) in OPTION_RULES.items()}

# Read by their own functions below
_NOT_BOUNDARIES = {"role", "ai_usage", "current_focus"}

_LANGUAGES = {
    "de": "de-DE", "german": "de-DE", "deutsch": "de-DE",
    "en": "en-US", "english": "en-US", "englisch": "en-US",
    "both": "de, en",  # See OPTION_RULES for the boundary
}


def generate_profile_from_session(session: OnboardingSession) -> UserProfile:
    """
    Transform OnboardingSession evidence → UserProfile.

    Args:
        session: Completed onboarding session

    Returns:
        UserProfile with inferred preferences
    """
    profile = UserProfile(
        # Same derivation as src.utils.get_user_id()
        id=uuid5(NAMESPACE_DNS, f"iris.user.{session.user_id}"),
        language=_extract_language(session),
        tone=_extract_tone(session),
        format_preference=_extract_format_preference(session),
        boundaries=_extract_boundaries(session),
        confidence=session.get_core_satisfaction_rate(),
        recent_context=f"Profile type: {session.profile_type.value if session.profile_type else 'general'}",
    )

    if allows_content_storage(profile):
        _, focus = _latest_answer(session, "current_focus")
        profile.current_projects = [focus] if focus else []

    return profile


def chosen_option(target: OnboardingTarget, answer: dict) -> Optional[str]:
    """The value of the option that the answer names, by value or label."""
    chosen = str(answer.get("chosen_option") or answer.get("answer") or "").strip().lower()
    for option in target.question_template.options or []:
        if chosen in (option["value"].lower(), option["label"].lower()):
            return option["value"]
    return None


def _latest_answer(session: OnboardingSession, target_id: str) -> tuple[Optional[str], str]:
    """
    Get the latest answer to a question.

    LLMs often pass the option's label or value as free text, so text that
    names an option counts as that option.

    Returns:
        (option value or None, free text)
    """
    target = session.targets.get(target_id)
    if target is None or not target.evidence:
        return None, ""

    data = target.evidence[-1]["data"]
    text = str(data.get("answer") or "").strip()
    option = chosen_option(target, data)
    if option is None:
        return None, text or str(data.get("chosen_option") or "").strip()
    names_option = chosen_option(target, {"answer": text}) is not None
    return option, "" if names_option else text


def _extract_language(session: OnboardingSession) -> str:
    """Extract the response language as a BCP 47 tag."""
    option, text = _latest_answer(session, "language")
    answer = option or text
    if answer.lower() in _LANGUAGES:
        return _LANGUAGES[answer.lower()]
    if re.fullmatch(r"[A-Za-z]{2}(-[A-Za-z]{2})?", answer):
        return answer
    return "en-US"


def _extract_tone(session: OnboardingSession) -> list[Tone]:
    """Extract tone preferences from role and communication style."""
    tones = [Tone.PROFESSIONAL]

    if re.search(r"engineer|develop|entwickler|program", session.role or "", re.IGNORECASE):
        tones.insert(0, Tone.TECHNICAL)

    if _latest_answer(session, "communication_formality")[0] == "contextual":
        tones.append(Tone.APPROACHABLE)

    return tones


def _extract_format_preference(session: OnboardingSession) -> FormatPreference:
    """Extract format preference from the answers about level of detail."""
    option, text = _latest_answer(session, "technical_depth")
    if re.search(r"problem.*solution|step.by.step|schritt", text, re.IGNORECASE | re.DOTALL):
        return FormatPreference.STEP_BY_STEP
    if option == "high_level":
        return FormatPreference.CONCISE
    if option == "detailed":
        return FormatPreference.DETAILED

    for target_id in ("documentation_style", "technical_breadth"):
        if _latest_answer(session, target_id)[0] == "comprehensive":
            return FormatPreference.DETAILED

    return FormatPreference.CONCISE


def _extract_boundaries(session: OnboardingSession) -> dict[str, str]:
    """Turn every preference answer into a rule; free text is kept verbatim."""
    boundaries = {}

    for target_id in session.targets:
        if target_id in _NOT_BOUNDARIES:
            continue

        option, text = _latest_answer(session, target_id)
        category, rule = OPTION_RULES.get((target_id, option), (None, None))
        if rule:
            boundaries[category] = f"{rule}. {text}" if text and target_id != "privacy" else rule
        elif text and target_id == "privacy":
            # Unclear privacy answer: take the cautious reading
            boundaries["storage"] = STORAGE_RULES["preferences_only"]
        elif text and (target_id != "language" or _extract_language(session) == "en-US"):
            boundaries[FREE_TEXT_CATEGORIES.get(target_id, target_id)] = text

    return boundaries
