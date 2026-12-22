"""Commit message schema: short summary, then open todos starting with ##."""

from src.commit_schema import apply_schema, format_message, parse_message, validate_message


def test_parse_keeps_summary_todos_and_trailers():
    text = (
        "Add git hooks\n"
        "\n"
        "Co-authored-by: Example <e@example.com>\n"
        "## Choose a host\n"
        "## Write docs\n"
        "# ignored comment\n"
    )
    summary, todos, trailers = parse_message(text)
    assert summary == "Add git hooks"
    assert todos == ["Choose a host", "Write docs"]
    assert trailers == ["Co-authored-by: Example <e@example.com>"]


def test_apply_schema_replaces_old_todos():
    text = "Fix login\n\n## Old item\n"
    result = apply_schema(text, ["Choose a host"])
    assert result == "Fix login\n\n## Choose a host\n"


def test_validate_requires_summary_and_current_todos():
    assert validate_message("\n## Choose a host\n", ["Choose a host"]) == (
        "Commit message needs a short summary of what changed."
    )
    assert "missing open todos" in validate_message("Fix login\n", ["Choose a host"])
    assert validate_message("Fix login\n\n## Choose a host\n", ["Choose a host"]) is None


def test_format_without_todos_is_only_the_summary():
    assert format_message("Fix login", []) == "Fix login\n"


def test_a_subject_with_a_type_is_no_trailer():
    from src.commit_schema import apply_schema, parse_message, validate_message

    text = apply_schema("docs: explain the parts\n\nCo-Authored-By: A <a@example.com>\n", ["Next step"])
    assert parse_message(text) == ("docs: explain the parts", ["Next step"], ["Co-Authored-By: A <a@example.com>"])
    assert validate_message(text, ["Next step"]) is None
