"""Command line tools: log viewer, storage report, iris-session, iris-server."""

import io
import json
import logging
import subprocess
import sys

import pytest

import src.inspect
import src.log_viewer
import src.session
from src.observability import get_logger, log_tool_call, setup_logging
from src.observability.logger import log_embedding, log_operation, log_retrieval, log_validation
from src.retrieval.bm25_search import invalidate_bm25
from src.utils import get_user_id
from tests.helpers import REPO, call, save_profile


def run(module, monkeypatch, capsys, *arguments):
    monkeypatch.setattr(sys, "argv", ["x", *arguments])
    result = module.main()
    return result, capsys.readouterr().out


@pytest.fixture
def logs():
    yield setup_logging()
    for handler in logging.getLogger("iris").handlers[:]:
        handler.close()
        logging.getLogger("iris").removeHandler(handler)


def test_log_viewer(logs, monkeypatch, capsys, iris_data_dir):
    logger = get_logger("server")
    log_tool_call(logger, "get_context", {"query": "my secret question", "days": 3, "category": "tone"})
    log_validation(logger, "messaging", True, 0)
    log_retrieval(logger, "my secret question", 2, "bm25")
    log_embedding(logger, 5, False)
    with log_operation(logger, "slow"):
        pass
    with pytest.raises(RuntimeError):
        with log_operation(logger, "broken"):
            raise RuntimeError("boom")
    logger.warning("careful")
    get_logger("other").error("bad")

    log = (iris_data_dir / "logs/iris_server.log").read_text(encoding="utf-8")
    assert "\x1b" not in log
    assert "my secret question" not in log

    viewer = src.log_viewer
    assert "Tool: get_context" in run(viewer, monkeypatch, capsys, "--detailed")[1]
    only_tool = run(viewer, monkeypatch, capsys, "--tool", "get_context")[1]
    assert "get_context" in only_tool and "careful" not in only_tool
    warnings = run(viewer, monkeypatch, capsys, "--level", "WARNING")[1]
    assert "careful" in warnings and "bad" in warnings and "get_context" not in warnings
    assert "bad" not in run(viewer, monkeypatch, capsys, "--module", "server")[1]
    assert "Showing 1 of 1" in run(viewer, monkeypatch, capsys, "--lines", "1")[1]
    assert viewer.format_log_line(viewer.parse_log_line("odd")) == "odd"


def test_log_viewer_without_log(monkeypatch, capsys):
    assert "not found" in run(src.log_viewer, monkeypatch, capsys)[1]


async def fill():
    await save_profile(boundaries={"x": "rule"})
    await call("log_output", content="Hello world", context="mail")
    invalidate_bm25(get_user_id())


def test_storage_report(monkeypatch, capsys):
    import asyncio

    assert "No users found" in run(src.inspect, monkeypatch, capsys, "--list-users")[1]
    assert "Not found" in run(src.inspect, monkeypatch, capsys)[1]
    asyncio.run(fill())
    assert str(get_user_id()) in run(src.inspect, monkeypatch, capsys, "--list-users")[1]
    report = run(src.inspect, monkeypatch, capsys, "--detailed", "--user-id", str(get_user_id()))[1]
    for expected in ("x: rule", "Hello world", "Count: 1 files"):
        assert expected in report


@pytest.mark.parametrize("name", ["SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"])
def test_session_command_takes_every_event(name, tmp_path):
    import asyncio

    asyncio.run(save_profile())
    result = subprocess.run(
        [sys.executable, "-m", "src.session"], cwd=REPO, text=True, encoding="utf-8", capture_output=True,
        input=json.dumps({"hook_event_name": name, "session_id": "a", "cwd": str(tmp_path), "future_field": 1}),
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert bool(result.stdout) == (name in ("SessionStart", "UserPromptSubmit"))


def test_status_command(monkeypatch, capsys):
    code, output = run(src.session, monkeypatch, capsys, "--status", "a")
    assert code == 0 and "IRIS" in output and output.count("\n") == 1


def test_damaged_files_do_not_stop_a_session(monkeypatch, capsys, iris_data_dir):
    import asyncio

    asyncio.run(save_profile())
    folder = iris_data_dir / "data/activity"
    folder.mkdir(parents=True)
    (folder / f"{get_user_id()}.json").write_text("{broken")
    event = {"hook_event_name": "SessionStart", "session_id": "a", "cwd": str(REPO)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    code, output = run(src.session, monkeypatch, capsys)
    assert code == 0 and "Current project" in output


def test_server_command():
    def server(*arguments):
        return subprocess.run([sys.executable, "-m", "src.server", *arguments], cwd=REPO,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)

    assert server("--help").returncode == 0
    assert "iris-mcp" in server("--version").stdout
    assert server().returncode == 0  # Ends when the client goes away
