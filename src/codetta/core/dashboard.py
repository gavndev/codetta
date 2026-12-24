"""The dashboard key (Settings → Music apps → Dashboard): lets a home page like Homepage show Codetta's
numbers. It reads those numbers and nothing else: it can't play, search or change anything, so a
dashboard's config never has to hold an app password."""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

log = logging.getLogger("codetta")


class DashboardStore:
    """dashboard.json (owner-only: it holds the key). No key: the dashboard address is off."""

    def __init__(self, file: Path) -> None:
        self.file = file
        self.lock = threading.Lock()
        self.key = ""
        try:
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, dict):
                self.key = str(data.get("key") or "")
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("Could not read %s, so the dashboard is off: %s", file.name, exc)

    def set(self, on: bool, new: bool = False) -> None:
        """Turn it on (keeping the key there is, unless ``new``) or off (the key is gone for good)."""
        with self.lock:
            key = "" if not on else self.key if self.key and not new else secrets.token_urlsafe(24)
            atomic_write(self.file, json.dumps({"key": key}), private=True)
            self.key = key  # only once it's saved

    def opens(self, key: str) -> bool:
        return bool(self.key) and hmac.compare_digest(key.encode(), self.key.encode())
