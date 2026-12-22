"""Shared fixtures: every test works in its own data folder, never in ~/.iris."""

import pytest

import src.onboarding.store
import src.profile.store
import src.retrieval.bm25_search
import src.storage.file_store


@pytest.fixture(autouse=True)
def iris_data_dir(tmp_path, monkeypatch):
    """Point IRIS at a temporary folder and drop stores cached by earlier tests."""
    root = tmp_path / "iris"
    monkeypatch.setenv("IRIS_DATA_DIR", str(root))
    for name in ("IRIS_AUTOSAVE", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(src.onboarding.store, "_store", None)
    monkeypatch.setattr(src.profile.store, "_default_store", None)
    monkeypatch.setattr(src.storage.file_store, "_output_store", None)
    monkeypatch.setattr(src.storage.file_store, "_profile_store", None)
    monkeypatch.setattr(src.retrieval.bm25_search, "_indices", {})
    return root
