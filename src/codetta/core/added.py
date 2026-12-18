"""When each music file was added to the library ("Recently added", and music apps' "created").

A file's modification time can't say this: Codetta saves tags by writing a fresh copy and swapping it
in, so every tag edit made a song look newly added. Instead the first time the index sees a path, its
date is kept here, in its own small file (``library-added.sqlite3`` in the config folder), so it
survives the search index being rebuilt. Tag edits keep the path and so the date; Codetta's own moves
and renames carry the date to the new path (``move``, fed from the activity log).

The first full scan of a library (a new install, or an existing one upgrading) dates every file by
its modification time, the best guess there is, so nothing changes on day one. After that a new file
is dated when Codetta first sees it, even if it was copied in with an old modification time.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path


class AddedDates:
    def __init__(self, db_path: Path | None) -> None:
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(db_path) if db_path else ":memory:", check_same_thread=False)
        if db_path is not None:
            self.db.execute("PRAGMA journal_mode=WAL")
            # synchronous stays FULL (the default): this is people's own data, which a power cut mustn't lose
            # (NORMAL is only for the search index, which can be rebuilt)
            self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS added (path TEXT PRIMARY KEY, at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        """)
        self.db.commit()
        self.seeded = self.db.execute("SELECT 1 FROM meta WHERE key = 'seeded'").fetchone() is not None
        self._known: set[str] = {p for (p,) in self.db.execute("SELECT path FROM added")}

    def note(self, items: Iterable[tuple[str, float]]) -> None:
        """Paths the index has (path, modification time in seconds): new ones get a date, known ones
        keep theirs. Before the first full scan finishes the date is the modification time, after it now."""
        now = time.time()
        with self._lock:
            rows = [(p, (m or now) if not self.seeded else now) for p, m in items if p and p not in self._known]
            if not rows:
                return
            self.db.executemany("INSERT OR IGNORE INTO added(path, at) VALUES (?, ?)", rows)
            self.db.commit()
            self._known.update(p for p, _ in rows)

    def mark_seeded(self) -> None:
        """The first full scan is done: from now on a new path is dated when it's first seen."""
        if self.seeded:
            return
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('seeded', ?)", (str(time.time()),))
            self.db.commit()
        self.seeded = True

    def move(self, pairs: Iterable[tuple[str, str]]) -> None:
        """Files Codetta moved or renamed (old, new): the date goes with them, even if the index
        already saw the new path (and dated it now) before hearing about the move."""
        pairs = [(a, b) for a, b in pairs if a and b and a != b]
        if not pairs:
            return
        with self._lock:
            for old, new in pairs:
                row = self.db.execute("SELECT at FROM added WHERE path = ?", (old,)).fetchone()
                if row is None:
                    continue
                self.db.execute("INSERT OR REPLACE INTO added(path, at) VALUES (?, ?)", (new, row[0]))
                self.db.execute("DELETE FROM added WHERE path = ?", (old,))
                self._known.discard(old)
                self._known.add(new)
            self.db.commit()

    def forget(self, paths: Iterable[str]) -> None:
        """Files that are gone from the library (seen by a full scan)."""
        rows = [(p,) for p in paths]
        if not rows:
            return
        with self._lock:
            self.db.executemany("DELETE FROM added WHERE path = ?", rows)
            self.db.commit()
            self._known.difference_update(p for (p,) in rows)

    def all(self) -> dict[str, float]:
        """Every known path -> when it was added (seconds)."""
        with self._lock:
            return dict(self.db.execute("SELECT path, at FROM added"))
