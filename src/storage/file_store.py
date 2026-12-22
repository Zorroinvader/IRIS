"""
File-Based Storage
==================

Local JSON file storage for profiles and outputs.

Storage structure:
~/.iris/
├── data/
│   └── profiles/
│       └── {user_id}.json
├── outputs/
│   └── {user_id}/
│       ├── 001_email_team.json
│       └── ...
└── metadata.json
"""

import json
import re
from pathlib import Path
from typing import Optional
from uuid import UUID

from src.profile.store import ProfileStore
from src.utils import file_lock, get_iris_root, utc_now, write_atomic


# ═══════════════════════════════════════════════════════════
# OUTPUT STORE
# ═══════════════════════════════════════════════════════════

class OutputStore:
    """
    File-based output storage.

    Stores outputs as JSON files in ~/.iris/outputs/{user_id}/
    """

    def __init__(self, root: Optional[Path] = None):
        """
        Initialize output store.

        Args:
            root: Storage root (defaults to ~/.iris/)
        """
        self.root = root or get_iris_root()
        self.outputs_dir = self.root / "outputs"
        self.outputs_dir.mkdir(parents=True, exist_ok=True)

    def _get_user_dir(self, user_id: UUID) -> Path:
        """Get user's output directory."""
        user_dir = self.outputs_dir / str(user_id)
        user_dir.mkdir(exist_ok=True)
        return user_dir

    def _get_next_output_id(self, user_id: UUID) -> str:
        """Generate next output ID (incremental)."""
        user_dir = self._get_user_dir(user_id)
        existing = list(user_dir.glob("*.json"))

        if not existing:
            return "001"

        # Get highest number
        numbers = [
            int(path.stem.split("_")[0])
            for path in existing
            if path.stem.split("_")[0].isdigit()
        ]

        next_num = max(numbers, default=0) + 1
        return f"{next_num:03d}"

    async def create(
        self,
        user_id: UUID,
        content: str,
        context: str,
        output_type: Optional[str] = None,
        metadata: Optional[dict] = None,
        created_at: Optional[str] = None
    ) -> dict:
        """
        Create a new output.

        Args:
            user_id: User UUID
            content: Output content
            context: Context/description
            output_type: Type (email, code, document, etc.)
            metadata: Additional metadata
            created_at: Time of an output from another computer (default: now)

        Returns:
            Created output dict with id
        """
        user_dir = self._get_user_dir(user_id)
        # Other sessions store outputs too: number and file belong together
        with file_lock(user_dir / "outputs"):
            output_id = self._get_next_output_id(user_id)

            # Create output dict
            output = {
                "id": output_id,
                "content": content,
                "context": context,
                "output_type": output_type,
                "created_at": created_at or utc_now().isoformat(),
                "metadata": metadata or {}
            }

            # Generate filename from context (sanitized)
            # Only word characters: "/" or ":" in the context must not reach the path
            context_slug = re.sub(r"\W+", "_", context.lower()).strip("_")[:30] or "output"
            filename = f"{output_id}_{context_slug}.json"
            path = user_dir / filename

            # Write output as JSON
            write_atomic(path, json.dumps(output, indent=2, ensure_ascii=False))

        return output

    async def read(self, user_id: UUID, output_id: str) -> Optional[dict]:
        """
        Read a specific output.

        Args:
            user_id: User UUID
            output_id: Output ID (e.g., "001")

        Returns:
            Output dict or None if not found
        """
        user_dir = self._get_user_dir(user_id)

        # Find file starting with output_id
        matches = list(user_dir.glob(f"{output_id}_*.json"))

        if not matches:
            return None

        return json.loads(matches[0].read_text(encoding="utf-8"))

    async def list_all(self, user_id: UUID) -> list[dict]:
        """
        List all outputs for a user.

        Args:
            user_id: User UUID

        Returns:
            List of output dicts (sorted by ID, oldest first)
        """
        user_dir = self._get_user_dir(user_id)
        outputs = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in user_dir.glob("*.json")
        ]

        # Numeric sort: as strings, "1000" would come before "999"
        return sorted(outputs, key=lambda o: int(o["id"]))

    async def delete(self, user_id: UUID, output_id: str) -> bool:
        """
        Delete an output.

        Args:
            user_id: User UUID
            output_id: Output ID

        Returns:
            True if deleted, False if not found
        """
        user_dir = self._get_user_dir(user_id)
        matches = list(user_dir.glob(f"{output_id}_*.json"))

        if not matches:
            return False

        matches[0].unlink()
        return True


# ═══════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════
# CONVENIENCE FUNCTIONS
# ═══════════════════════════════════════════════════════════

_profile_store: Optional[ProfileStore] = None
_output_store: Optional[OutputStore] = None


def get_profile_store() -> ProfileStore:
    """Get default ProfileStore instance."""
    global _profile_store
    if _profile_store is None:
        _profile_store = ProfileStore()
    return _profile_store


def get_output_store() -> OutputStore:
    """Get default OutputStore instance."""
    global _output_store
    if _output_store is None:
        _output_store = OutputStore()
    return _output_store


