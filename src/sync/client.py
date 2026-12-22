"""
Sync Service
============

`iris-sync`: keeps this device and Gaia in step. Runs in the
background by itself (see `iris-sync install`), whether or not an AI session is
open. IRIS only ever works with the files on this device.

  iris-sync setup URL DEVICE    connect this device; reads its token from stdin
  iris-sync install             run by itself from now on (macOS, Windows)
  iris-sync run                 exchange changes once
  iris-sync inbox FOLDER        also take the chat notes from this folder, now and with every run
  iris-sync search QUESTION     search the memory of all devices by meaning
  iris-sync status              connection and last sync

If Gaia is off, changes simply wait here until the next run.
A single file deleted here comes back from Gaia.
"""

import argparse
import json
import os
import plistlib
import shutil
import socket
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from src.sync.notes import read_inbox
from src.sync.records import (
    DELETED,
    KINDS,
    content_allowed,
    has_habits_file,
    read_all,
    same,
    write_contents,
    write_habit,
    write_profile,
)
from src.utils import get_iris_root, get_user_id, utc_now, write_atomic

ROUNDS = 50  # Each exchanges up to 500 entries
BATCH = 200


class SyncError(Exception):
    """A problem the user can read and act on."""


class Offline(SyncError):
    """Gaia cannot be reached right now."""


def folder() -> Path:
    path = get_iris_root() / "sync"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_config() -> dict:
    try:
        return json.loads((folder() / "config.json").read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise SyncError("This device is not connected. Run: iris-sync setup URL DEVICE") from e


def request(path: str, body: dict | None = None, timeout: float = 20) -> dict:
    config = load_config()
    call = urllib.request.Request(
        config["url"].rstrip("/") + path,
        None if body is None else json.dumps(body).encode(),
        {"Authorization": f"Bearer {config['token']}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise Offline(f"Gaia has a problem ({e.code})") from e
        raise SyncError(f"Gaia refused ({e.code}): {e.read(300).decode(errors='replace')}") from e
    except (OSError, ValueError) as e:
        raise Offline(f"Gaia is not reachable: {e}") from e


# ═══════════════════════════════════════════════════════════
# SYNC
# ═══════════════════════════════════════════════════════════

def open_state() -> sqlite3.Connection:
    """What Gaia and the device last agreed on: the base for finding and merging changes."""
    state = sqlite3.connect(folder() / "state.db", timeout=10, isolation_level=None)
    state.execute("CREATE TABLE IF NOT EXISTS agreed (kind, key, seq INTEGER, data, PRIMARY KEY (kind, key))")
    state.execute("CREATE TABLE IF NOT EXISTS position (one INTEGER PRIMARY KEY CHECK (one = 1), seq INTEGER)")
    state.execute("CREATE TABLE IF NOT EXISTS note (digest PRIMARY KEY)")
    return state


def sync() -> dict:
    """Exchange changes until both sides are the same. Returns counts."""
    sent = received = 0
    with closing(open_state()) as state:
        for _ in range(ROUNDS):
            agreed = {
                (kind, key): (seq, json.loads(data))
                for kind, key, seq, data in state.execute("SELECT kind, key, seq, data FROM agreed")
            }
            cursor = (state.execute("SELECT seq FROM position").fetchone() or (0,))[0]
            local = read_all()
            allowed = content_allowed()
            if allowed and has_habits_file():
                local |= {entry: DELETED for entry in agreed if entry[0] == "habit" and entry not in local}
            lost = {entry for entry in agreed if entry not in local and (allowed or entry[0] == "profile")}
            if lost:  # Deleted or damaged here: hand out everything again
                state.executemany("DELETE FROM agreed WHERE kind = ? AND key = ?", lost)
                agreed = {entry: value for entry, value in agreed.items() if entry not in lost}
                cursor = 0
            changed = [
                {"kind": kind, "key": key, "data": data, "base": agreed.get((kind, key), (0, None))[0]}
                for (kind, key), data in local.items()
                if not same(kind, data, agreed.get((kind, key), (0, None))[1])
            ]
            answer = request("/sync", {"cursor": cursor, "changes": changed[:BATCH]})
            if answer.get("reset"):
                state.execute("DELETE FROM agreed")
                state.execute("DELETE FROM position")
                state.execute("DELETE FROM note")
                continue

            contents, accepted = [], []
            again = len(changed) > BATCH or answer["more"]
            for change in answer["changes"]:
                kind, key, theirs = change["kind"], change["key"], change["data"]
                if kind not in KINDS or (kind != "profile" and not allowed):
                    continue  # From a newer IRIS, or the user wants no contents here
                base = agreed.get((kind, key), (0, None))[1]
                if same(kind, local.get((kind, key)), theirs):
                    sent += not same(kind, base, theirs)
                else:
                    received += 1
                    again = True  # If merging changed it, the result goes out in the next round
                    if kind == "profile":
                        write_profile(base, theirs)
                    elif kind == "habit":
                        write_habit(key, base, theirs)
                    else:
                        contents.append((kind, theirs))
                accepted.append((kind, key, change["seq"], json.dumps(theirs)))
            if contents:
                write_contents(contents)
            # Only now: an interrupted sync starts again here
            state.executemany("REPLACE INTO agreed VALUES (?, ?, ?, ?)", accepted)
            if answer["changes"]:
                state.execute("REPLACE INTO position VALUES (1, ?)", (answer["changes"][-1]["seq"],))
            if not again:
                break
    write_atomic(folder() / "last.json", json.dumps({"at": utc_now().isoformat()}))
    return {"sent": sent, "received": received}


def sync_notes() -> int:
    """Hand new and changed chat notes to Gaia. Returns how many it stored."""
    config = load_config()
    if not config.get("inbox") or not content_allowed():
        return 0
    stored = 0
    found, _ = read_inbox(Path(config["inbox"]), config.get("share_private", False))
    with closing(open_state()) as state:
        known = {digest for (digest,) in state.execute("SELECT digest FROM note")}
        new = [digest for digest in found if digest not in known]
        for start in range(0, len(new), BATCH):
            part = new[start:start + BATCH]
            stored += request("/notes", {"notes": [found[digest] for digest in part]})["stored"]
            state.executemany("REPLACE INTO note VALUES (?)", [(digest,) for digest in part])
    return stored


def is_connected() -> bool:
    """Whether this device belongs to Gaia, reachable or not."""
    return (get_iris_root() / "sync" / "config.json").exists()


def ask(path: str, body: dict, timeout: float = 9) -> dict | None:
    """Ask Gaia while the user waits, None without a connection."""
    try:
        # A sleeping PC does not answer at all: find out quickly
        address = urlsplit(load_config()["url"])
        socket.create_connection((address.hostname, address.port or 80), timeout=1.5).close()
        return request(path, body, timeout)
    except (SyncError, OSError, KeyError):  # KeyError: only a folder of chat notes is set up
        return None


def search_memory(query: str) -> dict | None:
    """
    What Gaia finds for the question, None without a connection: "hits", the entries of
    all devices that help, and "habits", the keys of the habits, closest to it first
    (None from a Gaia that does not order them yet).
    """
    answer = ask("/search", {"query": query})
    return answer and {"hits": answer["hits"], "habits": answer.get("habits")}


def deep_search(query: str) -> list[dict] | None:
    """Entries of all devices that help with the question, None without a connection."""
    answer = search_memory(query)
    return answer and answer["hits"]


def fetch_history(project: str | None, first: str | None, last: str | None) -> list[dict] | None:
    """Events of all devices, None without a connection."""
    answer = ask("/history", {"project": project, "first": first, "last": last})
    return answer and answer["events"]


# ═══════════════════════════════════════════════════════════
# BACKGROUND SERVICE
# ═══════════════════════════════════════════════════════════

LABEL = "iris.sync"
TASK = "IRIS-Abgleich"  # Name in the Windows task scheduler


def install() -> str:
    """Run by itself every two minutes, on macOS also right after a change here."""
    load_config()
    # On Windows the variant without a console window
    command = shutil.which("iris-syncw" if sys.platform == "win32" else "iris-sync")
    if not command:
        raise SyncError("iris-sync is not installed")
    if sys.platform == "win32":
        subprocess.run(
            ["schtasks", "/create", "/f", "/tn", TASK, "/sc", "minute", "/mo", "2", "/tr", f'"{command}" run --quiet'],
            check=True, capture_output=True,
        )
        return f"Runs in the background from now on (task {TASK})"
    if sys.platform != "darwin":
        raise SyncError("Only on macOS and Windows. Elsewhere let cron run `iris-sync run --quiet` every two minutes.")
    data = get_iris_root() / "data"
    watched = [data / "profiles", data / "projects", data / "habits", data / "memory" / "summaries" / str(get_user_id())]
    for path in watched:
        path.mkdir(parents=True, exist_ok=True)
    agent = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    agent.parent.mkdir(parents=True, exist_ok=True)
    agent.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [command, "run", "--quiet"],
        "EnvironmentVariables": {"IRIS_DATA_DIR": str(get_iris_root())},
        "RunAtLoad": True,
        "StartInterval": 120,
        "WatchPaths": [str(path) for path in watched],
        "ProcessType": "Background",
        "StandardErrorPath": str(folder() / "error.log"),
    }))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(agent)], check=True, capture_output=True)
    return f"Runs in the background from now on ({agent})"


# ═══════════════════════════════════════════════════════════
# COMMAND
# ═══════════════════════════════════════════════════════════

def save_config(config: dict) -> None:
    path = folder() / "config.json"
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")


def set_inbox(inbox: Path, share_private: bool = False) -> str:
    inbox = inbox.expanduser().resolve()
    if not inbox.is_dir():
        raise SyncError(f"{inbox} is not a folder")
    save_config({**load_config(), "inbox": str(inbox), "share_private": share_private})
    return f"Stored {sync_notes()} notes\n{describe_inbox()}"


def describe_inbox() -> str:
    config = load_config()
    if not config.get("inbox"):
        return "Chat notes: no folder"
    notes, problems = read_inbox(Path(config["inbox"]), config.get("share_private", False))
    private = sum(note["private"] for note in notes.values())
    state = "all readable by every AI" if config.get("share_private") else f"{private} of them private"
    lines = [f"Chat notes: {len(notes)} in {config['inbox']}, {state}"]
    return "\n".join([*lines, *(f"- not usable: {name}: {reason}" for name, reason in problems.items())])


def setup(url: str, device: str) -> str:
    token = sys.stdin.readline().strip()
    if not url.startswith(("http://", "https://")) or not token:
        raise SyncError("Needed: an http address, and the token of the device on stdin")
    save_config({"url": url, "device": device, "token": token})
    return f"Connected as {request('/status')['device']}"


def describe_status() -> str:
    try:
        last = json.loads((folder() / "last.json").read_text(encoding="utf-8"))["at"][:16].replace("T", " ") + " UTC"
    except FileNotFoundError:
        last = "never"
    remote = request("/status")
    entries = ", ".join(f"{n} {kind}" for kind, n in sorted(remote["entries"].items())) or "none"
    return (
        f"Device: {remote['device']}\nLast sync: {last}\nOn Gaia: {entries}\n"
        f"Not searchable yet: {remote['not_indexed']}\nDevices: {', '.join(remote['devices'])}\n{describe_inbox()}"
    )


def format_hits(hits: list[dict]) -> str:
    unsure = any(hit.get("unsure") for hit in hits)
    note = "*Closest entries, not checked by the filter: ignore what does not fit.*\n\n" if unsure else ""
    return note + "\n\n".join(f"### {h['title']} ({h['kind']}, {h['date'][:10]})\n{h['text']}" for h in hits)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="iris-sync", description="Keep this device and Gaia in step")
    commands = parser.add_subparsers(dest="command", required=True)
    connect = commands.add_parser("setup", help="connect this device; reads its token from stdin")
    connect.add_argument("url")
    connect.add_argument("device")
    run = commands.add_parser("run", help="exchange changes once")
    run.add_argument("--quiet", action="store_true", help="no output, also if Gaia is off")
    inbox = commands.add_parser("inbox", help="take chat notes from this folder")
    inbox.add_argument("folder", type=Path)
    inbox.add_argument("--share-private", action="store_true", help="also let every AI read notes marked private")
    commands.add_parser("install", help="run in the background from now on")
    commands.add_parser("status", help="connection and last sync")
    commands.add_parser("search", help="search the memory of all devices").add_argument("question")
    arguments = parser.parse_args()
    try:
        match arguments.command:
            case "setup":
                print(setup(arguments.url, arguments.device))
            case "inbox":
                print(set_inbox(arguments.folder, arguments.share_private))
            case "install":
                print(install())
            case "status":
                print(describe_status())
            case "search":
                print(format_hits(request("/search", {"query": arguments.question}, 60)["hits"]) or "Nothing found")
            case "run":
                counts = sync()
                noted = sync_notes()
                if not arguments.quiet:
                    print(f"Sent {counts['sent']}, received {counts['received']}, chat notes {noted}")
    except Offline as e:
        if arguments.command == "run" and arguments.quiet:
            return 0  # Normal while the PC sleeps
        print(e, file=sys.stderr)
        return 1
    except SyncError as e:
        print(e, file=sys.stderr)
        return 1
    except ValueError as e:  # Also from pydantic and json: a damaged file, or an entry of a newer IRIS
        print(f"An entry cannot be read, nothing was lost. Is IRIS up to date here? {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
