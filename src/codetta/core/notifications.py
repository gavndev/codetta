"""Notifications: only what truly matters, from things Codetta does on its own.

Things *you* do (save, organize, a MusicBrainz match) already answer with a toast and land in the
activity log. A notification is for the rest, and only when it needs you or something went wrong:

- ``inbox``: albums in the inbox are waiting for you (ready to file, or need a look). Albums that
  filed themselves don't notify: that's what you asked for.
- ``soulseek``: a download to check, a source to pick, or a download that didn't work.
- ``problem``: a connection stopped working in the background (the music server or Lidarr can't
  be reached, ListenBrainz refuses the token), once until it works again.
- ``update`` and ``warning``: a new version is out (only with the update check on), settings
  saved by a newer Codetta. Always shown.

The first three can be switched off in Settings → Notifications (``notification-settings.json``).
Kept in ``notifications.json`` in the config folder (the newest 200).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

KEEP = 200
CHOOSABLE = ("inbox", "soulseek", "problem")  # kinds people can switch off; update/warning always show


class Notifications:
    def __init__(self, file: Path) -> None:
        self.file = file
        self.settings_file = file.with_name("notification-settings.json")
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._next = 1
        self.off: set[str] = set()
        self.listeners: list = []  # called with each new notification (phone notifications, core/push.py)
        try:
            data = json.loads(self.settings_file.read_text("utf-8"))
            self.off = {k for k in data.get("off", []) if k in CHOOSABLE}
        except (OSError, ValueError, AttributeError):
            pass
        try:
            data = json.loads(file.read_text("utf-8"))
            if isinstance(data, list):
                self._items = [n for n in data if isinstance(n, dict) and isinstance(n.get("id"), int)][-KEEP:]
                self._next = max((n["id"] for n in self._items), default=0) + 1
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        try:
            atomic_write(self.file, json.dumps(self._items, ensure_ascii=False))
        except OSError:
            pass  # a read-only config folder: notifications still work until restart

    def choices(self) -> dict[str, bool]:
        return {k: k not in self.off for k in CHOOSABLE}

    def choose(self, on: dict[str, bool]) -> dict[str, bool]:
        """Switch kinds on or off (OSError when the config folder can't be written)."""
        with self._lock:
            off = set(self.off)
            for k, v in on.items():
                if k in CHOOSABLE:
                    (off.discard if v else off.add)(k)
            atomic_write(self.settings_file, json.dumps({"off": sorted(off)}))
            self.off = off
        return self.choices()

    def add(self, kind: str, title: str, body: str = "", action: dict | None = None, key: str | None = None) -> dict | None:
        """Add one. ``key`` makes it once-only (e.g. "update:0.6.0" is never repeated).
        ``action`` tells the page what tapping it does: {"open": "inbox"|"news"|"folder", "path": ...}."""
        with self._lock:
            if kind in self.off:
                return None
            if key and any(n.get("key") == key for n in self._items):
                return None
            n = {"id": self._next, "time": int(time.time()), "kind": kind, "title": title[:200], "body": body[:1000],
                 "action": action or None, "key": key, "read": False}
            self._next += 1
            self._items.append(n)
            del self._items[:-KEEP]
            self._save()
        for listener in self.listeners:
            try:
                listener(dict(n))
            except Exception:  # noqa: BLE001 - a listener never stops the notification itself
                pass
        return n

    def problem(self, name: str, title: str, body: str, action: dict | None = None) -> dict | None:
        """Something stopped working in the background: notify once, until ``fixed(name)``.
        Not again after a restart while the last one about it is still unread."""
        with self._lock:
            last = next((n for n in reversed(self._items) if str(n.get("key", "")).startswith(f"problem:{name}:")), None)
            if last and (not last["read"] or last["key"].endswith(":open")):
                return None
        return self.add("problem", title, body, action, key=f"problem:{name}:open")

    def fixed(self, name: str) -> None:
        """It works again: the next time it stops, that's news."""
        with self._lock:
            for n in self._items:
                if n.get("key") == f"problem:{name}:open":
                    n["key"] = f"problem:{name}:{n['id']}"
                    self._save()

    def recent(self, after_id: int = 0, limit: int = 50) -> dict:
        with self._lock:
            items = [n for n in self._items if n["id"] > after_id][-limit:]
            unread = sum(not n["read"] for n in self._items)
            return {"items": list(reversed(items)), "unread": unread, "last_id": self._next - 1}

    def mark_read(self, ids: list[int] | None = None) -> None:
        with self._lock:
            for n in self._items:
                if ids is None or n["id"] in ids:
                    n["read"] = True
            self._save()

    def clear(self) -> None:
        with self._lock:
            self._items = []
            self._save()

