"""Each person's preferences, kept with their account so every browser they sign in on matches:
Safari, the same Codetta added to the Home Screen (which keeps its own storage on an iPhone), a
computer. The page keeps working from its own copy (localStorage) and sends each change here.

Only known preference names are kept (theme, language, album colours...), never where you left off
on a device (volume, the queue). A preference reset to its default is kept as None, so another
device doesn't bring its old value back.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

# The page's names for them (localStorage keys).
SYNCED = frozenset({
    "codetta-theme", "codetta-lang", "codetta-folder-view", "codetta-layout", "codetta-yours-menu",
    "codetta-advanced", "codetta-album-bg", "codetta-mark-heart", "codetta-mark-star", "codetta-mark-badge", "codetta-motion", "codetta-autoplay", "codetta-autoplay-mode",
    "codetta-smart-shuffle", "codetta-quality-badges", "codetta-festive", "codetta-festive-snow", "codetta-festive-bank",
    "codetta-stats-period", "codetta-yours-played",
    "codetta-missing-off", "codetta-missing-show", "codetta-acoustid-notice", "codetta-sort-albums", "codetta-sort-songs",
})
MAX_VALUE = 64
_VALUE = re.compile(r"^[\w .:,+-]*$")  # short words and numbers: these are choices, never text


class PrefStore:
    def __init__(self, file: Path) -> None:
        self.file = file
        self._lock = threading.Lock()
        try:
            data = json.loads(file.read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        self.people: dict[str, dict[str, str | None]] = {
            user: {k: v for k, v in prefs.items() if k in SYNCED and (v is None or isinstance(v, str))}
            for user, prefs in (data if isinstance(data, dict) else {}).items() if isinstance(prefs, dict)}

    def get(self, user: str) -> dict[str, str | None]:
        return dict(self.people.get(user, {}))

    def set(self, user: str, changes: dict[str, str | None]) -> dict[str, str | None]:
        """Take these changes (None: back to the default). Unknown names and odd values are refused."""
        for k, v in changes.items():
            if k not in SYNCED:
                raise ValueError(f"Not a preference Codetta keeps: {k}")
            if v is not None and (len(v) > MAX_VALUE or not _VALUE.match(v)):
                raise ValueError(f"That isn't a value for {k}")
        with self._lock:
            mine = self.people.setdefault(user, {})
            mine.update(changes)
            atomic_write(self.file, json.dumps(self.people, ensure_ascii=False))
            return dict(mine)

    def forget(self, user: str) -> None:
        with self._lock:
            if self.people.pop(user, None) is not None:
                atomic_write(self.file, json.dumps(self.people, ensure_ascii=False))
