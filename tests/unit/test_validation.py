"""check_draft: use case, every rule, and the report for the LLM."""

from uuid import uuid4

import pytest

from src.profile import FormatPreference, Tone
from src.validation import UseCase, detect_use_case
from src.validation import mcp_sampling
from src.validation.deterministic import CodingValidator
from src.validation.models import Severity
from tests.helpers import call, save_profile


@pytest.mark.parametrize("context, draft, expected", [
    ("mail", "Hi Anna, the meeting is at three.", UseCase.MESSAGING),
    ("", "", UseCase.MESSAGING),
    ("function", "def add(a, b):\n    return a + b\n\nimport os\n", UseCase.CODING),
    ("script", "```python\nprint(1)\n```", UseCase.CODING),
    ("fix server.py", "Changed the port.", UseCase.CODING),
])
def test_use_case(context, draft, expected):
    assert detect_use_case(context, draft) == expected


@pytest.mark.parametrize("code, message, severity", [
    ("x = 1  # TODO: rename", "TODO", Severity.INFO),
    ("print(x)", "print()", Severity.WARNING),
    ("try:\n    f()\nexcept:\n    pass", "Bare", Severity.WARNING),
    ('token = "abcd1234"', "credentials", Severity.ERROR),
    ('db.execute("DELETE FROM t WHERE id = {}".format(i))', "SQL", Severity.WARNING),
])
async def test_coding_rules(code, message, severity):
    issues = await CodingValidator().validate(code, uuid4())
    assert [(message in i.message, i.severity) for i in issues] == [(True, severity)]


@pytest.mark.parametrize("code", [
    "import logging\nlogging.info('x')",
    "try:\n    f()\nexcept ValueError:\n    pass",
    'password = os.environ["PASSWORD"]',
    'message = f"Please select {name}"',
    "blueprint(app)",
])
async def test_clean_code_has_no_issues(code):
    assert await CodingValidator().validate(code, uuid4()) == []


LONG = "word " * 250


@pytest.mark.parametrize("profile, draft, expected", [
    ({"tone": [Tone.CASUAL]}, "Dear Sir or Madam, " + "here is the report. " * 4, "Too formal"),
    ({"tone": [Tone.FORMAL]}, "Hey there, " + "here is the report. " * 4, "too casual"),
    ({"format_preference": FormatPreference.CONCISE}, LONG, "250 words"),
    ({"format_preference": FormatPreference.BULLET_POINTS}, LONG, "bullet points"),
    ({"boundaries": {"jargon": "No corporate jargon"}}, "We circle back " + "on this soon. " * 4, "circle back"),
    ({}, "Too short.", "Very short"),
    ({"tone": [Tone.CASUAL]}, "Hi Anna, " + "here is the report. " * 4, "Validation Passed"),
])
@pytest.mark.parametrize("tool", ["check_draft", "validate_fresh_context"])
async def test_messages_through_the_tool(tool, profile, draft, expected):
    await save_profile(**profile)
    assert expected in await call(tool, draft=draft, context="mail", original_task="t")


@pytest.mark.parametrize("draft, context, use_case, failed", [
    ('```py\napi_key = "abcd1234"\n```', "code", "coding", True),
])
async def test_only_errors_block(draft, context, use_case, failed):
    await save_profile()
    report = await call("check_draft", draft=draft, context=context)
    assert f"**Use Case:** {use_case}" in report
    assert ("Failed" in report) == failed


async def test_empty_draft_is_refused():
    await save_profile()
    for tool in ("check_draft", "validate_fresh_context"):
        assert "cannot be empty" in await call(tool, draft="  ", context="mail")


async def test_semantic_issues_are_added_when_sampling_works(monkeypatch):
    async def answer(*_, **__):
        return '{"issues": [{"severity": "error", "message": "Wrong topic"}]}'

    monkeypatch.setattr(mcp_sampling, "_sampling_available", True)
    monkeypatch.setattr(mcp_sampling, "request_sampling", answer)
    await save_profile()
    for draft, context in (("Hi, all done.", "mail"), ("```py\nx\n```", "code")):
        report = await call("check_draft", draft=draft, context=context)
        assert "Wrong topic" in report and "hybrid" in report


@pytest.mark.parametrize("response", ["no json", '{"issues": [{"severity": "odd", "message": "x"}]}', '{"issues": [{}]}'])
def test_unusable_sampling_answers_are_ignored(response):
    assert mcp_sampling.MCPSamplingValidator()._parse_validation_response(response) == []
