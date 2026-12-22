"""
Utility Functions
=================

Common utilities used across IRIS.
"""

import asyncio
import getpass
import os
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_DNS, UUID, uuid4, uuid5


def get_iris_root() -> Path:
    """
    Get the IRIS storage root and create it if needed.

    Uses IRIS_DATA_DIR if set, otherwise ~/.iris/.
    """
    configured = os.getenv("IRIS_DATA_DIR")
    root = Path(configured).expanduser() if configured else Path.home() / ".iris"
    root.mkdir(parents=True, exist_ok=True)
    return root


def utc_now() -> datetime:
    """Current UTC time without tzinfo (the format of all stored timestamps)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def write_atomic(path: Path, text: str) -> None:
    """Replace a file in one step: readers see the old or the new one, never half of it."""
    temporary = path.with_name(f"{path.name}.{uuid4().hex[:8]}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _try_lock(lock: Path, stale: float) -> bool:
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except (FileExistsError, PermissionError):  # Windows: being deleted
        try:
            if time.time() - lock.stat().st_mtime > stale:
                lock.unlink(missing_ok=True)
        except OSError:
            pass
        return False


@contextmanager
def file_lock(path: Path, wait: float = 3.0, stale: float = 10.0):
    """
    Let one process at a time read, change and write a file.

    Never blocks for good: a lock left by a crash expires, and after `wait`
    seconds the work goes on without it. Do not await inside: use
    async_file_lock for that.
    """
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + wait
    while not (owned := _try_lock(lock, stale)) and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield
    finally:
        if owned:
            lock.unlink(missing_ok=True)


@asynccontextmanager
async def async_file_lock(path: Path, wait: float = 3.0, stale: float = 10.0):
    """file_lock for code that awaits: other calls in this process go on meanwhile."""
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + wait
    while not (owned := _try_lock(lock, stale)) and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    try:
        yield
    finally:
        if owned:
            lock.unlink(missing_ok=True)


def get_system_user() -> str:
    """
    Get the current system username.

    Returns:
        System username (e.g., "jdoe")
    """
    return getpass.getuser()


def get_user_id() -> UUID:
    """
    Get consistent UUID for the current system user.

    Uses UUID5 with DNS namespace for deterministic generation.
    Same user always gets same UUID across sessions.

    Returns:
        UUID for current system user
    """
    username = get_system_user()
    return uuid5(NAMESPACE_DNS, f"iris.user.{username}")


def iris_response(content: str) -> str:
    """
    Format response with IRIS Janus logo.

    Prepends the Janus butler face to all tool responses.
    Two-faced design: left looks at past (memory), right looks at present (context).

    Args:
        content: Response content

    Returns:
        Formatted response with Janus logo
    """
    return f"**( ←_• )( •_→ )** {content}"
