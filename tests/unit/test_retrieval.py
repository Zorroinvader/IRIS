"""Local search by words, used while Gaia is not reachable. No API key involved."""

from src.retrieval.hybrid import format_outputs_for_llm, retrieve_relevant_outputs
from src.utils import get_user_id
from tests.helpers import call, save_profile


async def test_log_output_needs_no_key():
    await save_profile()
    answer = await call("log_output", content="Bake a loaf today", context="note")
    assert "logged" in answer and "Embedding" not in answer
    assert "Bake a loaf" in await call("get_context", query="loaf")


async def test_keyword_ranking():
    await save_profile()
    for content in ("apple banana", "apple apple apple", "cherry"):
        await call("log_output", content=content, context="note")
    results = await retrieve_relevant_outputs(get_user_id(), "Apple?", top_k=5)
    assert [o["content"] for o, _ in results] == ["apple apple apple", "apple banana"]
    assert results[0][1] == 1.0
    assert len(await retrieve_relevant_outputs(get_user_id(), "apple", top_k=1)) == 1
    assert await retrieve_relevant_outputs(get_user_id(), "") == []
    assert "No relevant" in format_outputs_for_llm([])


async def test_output_of_another_session_is_found():
    """Each Claude session has its own server, all share the files."""
    from src.storage.file_store import OutputStore

    await save_profile()
    await call("log_output", content="first", context="note")
    await call("get_context", query="first")
    await OutputStore().create(get_user_id(), "ripe pineapple", "note")
    assert "ripe" in await call("get_context", query="pineapple")
