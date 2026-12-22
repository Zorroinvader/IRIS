"""The Claude Code plugins, checked by Claude Code itself."""

import json
import shutil
import subprocess

import pytest

from tests.helpers import REPO

PLUGINS = sorted(p.name for p in (REPO / "plugins").iterdir() if p.is_dir())
# iris-grok is for Grok Build and has no Claude Code module to run
CHECKS = [("validate", p) for p in PLUGINS] + [
    ("test", p) for p in PLUGINS if (REPO / "plugins" / p / ".claude-plugin").is_dir()
]


def claude(*arguments):
    result = subprocess.run(["claude", "plugin", *arguments], cwd=REPO, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    return result.returncode, result.stdout + result.stderr


@pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code is not installed")
@pytest.mark.parametrize("command, plugin", CHECKS)
def test_plugin(command, plugin):
    code, output = claude(command, f"plugins/{plugin}")
    assert code == 0, output


def test_marketplace_matches_the_plugins():
    marketplace = json.loads((REPO / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    for entry in marketplace["plugins"]:
        manifest = REPO / entry["source"] / ".claude-plugin/plugin.json"
        assert json.loads(manifest.read_text(encoding="utf-8"))["name"] == entry["name"]
