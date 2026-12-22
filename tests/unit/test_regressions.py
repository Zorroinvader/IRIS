"""One test per bug that was found in the repo audit."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from src.profile import FormatPreference, Tone, UserProfile
from src.retrieval.bm25_search import BM25Index
from src.storage.file_store import get_output_store
from src.validation import UseCase, detect_use_case
from src.validation.deterministic import CodingValidator, MessagingValidator

REPO = Path(__file__).resolve().parents[2]


# Retrieval and storage

def test_bm25_finds_a_single_document():
    index = BM25Index()
    index.build([{"id": "001", "content": "Podcast status, finally!"}])
    assert [i for i, _ in index.search("status")] == ["001"]
    assert index.search("unrelated") == []


async def test_outputs_keep_numeric_order(monkeypatch):
    user, store = uuid4(), get_output_store()
    for output_id in ("999", "1000"):
        monkeypatch.setattr(store, "_get_next_output_id", lambda _, value=output_id: value)
        await store.create(user, "text", "a/b: c?")
    assert [o["id"] for o in await store.list_all(user)] == ["999", "1000"]


# Use case detection

@pytest.mark.parametrize("draft", [
    "Please have a look at https://example.com/report and tell me what you think.",
    "Write to anna@example.com or see example.com for details.",
    "The layout of this page needs a new module.",
    "This is an important first class service. We import goods.",
])
def test_normal_text_is_messaging(draft):
    assert detect_use_case("email", draft) == UseCase.MESSAGING


# Validators

def messages(issues):
    return " | ".join(i.message for i in issues)


def test_tone_checks_match_whole_openings():
    validator = MessagingValidator()
    formal = UserProfile(tone=[Tone.PROFESSIONAL])
    casual = UserProfile(tone=[Tone.CASUAL])
    assert validator._check_tone("History shows that this works.", formal) == []
    assert validator._check_tone("Hi Anna, all done.", formal)
    assert validator._check_tone("Dear Sir or Madam, hello", casual)


def test_numbered_list_counts_as_list():
    profile = UserProfile(format_preference=FormatPreference.BULLET_POINTS)
    assert MessagingValidator()._check_format("1. " + "word " * 100, profile) == []


def test_jargon_list_with_trailing_comma():
    profile = UserProfile(boundaries={"jargon": "Avoid: synergize, leverage,"})
    assert MessagingValidator()._check_boundaries("Plain text", profile) == []
    assert MessagingValidator()._check_boundaries("We leverage this", profile)


@pytest.mark.parametrize("code, risky", [
    ('cur.execute("SELECT * FROM t WHERE id = %s", (user_id,))', False),
    ('cur.execute(f"SELECT * FROM t WHERE id = {user_id}")', True),
    ('cur.execute("SELECT * FROM t WHERE id = %s" % user_id)', True),
    ('cur.execute("SELECT * FROM t WHERE id = " + user_id)', True),
])
async def test_sql_injection_check(code, risky):
    found = messages(await CodingValidator().validate(code, uuid4()))
    assert ("SQL injection" in found) == risky


@pytest.mark.parametrize("code, leaked", [
    ('api_key = "sk-abc-123_xyz"', True),
    ('password = "${DB_PASSWORD}"', False),
])
async def test_credentials_check(code, leaked):
    found = messages(await CodingValidator().validate(code, uuid4()))
    assert ("credentials" in found) == leaked


# Configuration


def test_repo_config_has_no_machine_paths():
    server = json.loads((REPO / ".mcp.json").read_text())["mcpServers"]["iris"]
    assert server["command"] == "iris-server"


