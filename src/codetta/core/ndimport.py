"""Bring in what you had in Navidrome: favourites, ratings and play counts (of songs, albums and
artists), playlists, and the play history (newer versions of Navidrome keep one, since late 2025), so moving to
Codetta doesn't start you from nothing.

It reads a copy of Navidrome's database (``navidrome.db``, or one of the backups Navidrome makes)
that you upload: only reading, through a few plain queries on the tables named below, with the file
opened read-only and SQLite's defensive settings on, since the file comes from outside.

Navidrome's songs are found in your library by their path first: Navidrome and Codetta usually read
the same folders, mounted in different places, so the end of the path (file name and the folders
above it) is what's compared. A song moved since falls back to its MusicBrainz recording ID, then
its title, artist and album, as the ListenBrainz import does.

What's brought in never overrules what you've done in Codetta: a favourite or rating you already
have stays, and play counts are added to Codetta's (they're plays Codetta never saw). Everything
it adds is written down (``Listening.import_marks``), so **Take it out** removes exactly that and
nothing else, and bringing in the same file again replaces the last import instead of adding it twice.
"""

from __future__ import annotations

import re
import sqlite3
import json
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from codetta.core.index import sfold
from codetta.core.lbimport import SAME_PLAY, Matcher

SOURCE = "Navidrome"
TABLES = ("user", "media_file", "annotation")  # without these it isn't a Navidrome database
MAX_SECONDS = 120  # reading one file: a safety stop for a file built to never finish
MAX_PLAYLIST = 10_000


class NavidromeError(Exception):
    pass


def when(value) -> float | None:
    """A Navidrome time, however that version stored it: Unix milliseconds (since late 2026), Unix
    seconds, or text ("2024-05-01 12:34:56.789+00:00"). None for empty or "zero" times."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        x = float(value)
        x = x / 1000 if x > 1e11 else x
        return x if x > 86400 else None
    text = str(value).strip().replace("T", " ").replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        m = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", text)
        if not m:
            return None
        dt = datetime.fromisoformat(m.group(1))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp() if dt.year > 1970 else None


@dataclass
class NdSong:
    id: str
    path: str
    title: str = ""
    artist: str = ""
    album: str = ""
    album_id: str = ""
    mbid: str = ""


@dataclass
class NdPlaylist:
    id: str
    name: str
    comment: str = ""
    songs: list[str] = field(default_factory=list)  # Navidrome song IDs, in order


class NavidromeDB:
    """A Navidrome database file, read-only."""

    def __init__(self, path: Path) -> None:
        uri = f"file:{path}?mode=ro&immutable=1"
        try:
            self.db = sqlite3.connect(uri, uri=True, check_same_thread=False)
            if hasattr(sqlite3, "SQLITE_DBCONFIG_DEFENSIVE"):
                self.db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            self.db.execute("PRAGMA trusted_schema = OFF")  # nothing in the file's own schema gets to run
            deadline = time.monotonic() + MAX_SECONDS
            self.db.set_progress_handler(lambda: int(time.monotonic() > deadline), 100_000)
            kinds = dict(self.db.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view')"))
        except sqlite3.DatabaseError:
            raise NavidromeError("That isn't a Navidrome database. Look for navidrome.db in Navidrome's data folder.") from None
        if any(kinds.get(t) != "table" for t in TABLES):
            self.close()
            raise NavidromeError("That isn't a Navidrome database. Look for navidrome.db in Navidrome's data folder.")
        self.tables = {name for name, kind in kinds.items() if kind == "table"}

    def close(self) -> None:
        self.db.close()

    def _columns(self, table: str) -> set[str]:
        return {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")} if table in self.tables else set()  # noqa: S608

    def _rows(self, sql: str, args: tuple = ()) -> list[tuple]:
        try:
            return self.db.execute(sql, args).fetchall()
        except sqlite3.DatabaseError as exc:
            raise NavidromeError(f"Couldn't read this Navidrome database: {exc}") from None

    def users(self) -> list[dict]:
        """Everyone in it, with how much each has to bring in."""
        name = "user_name" if "user_name" in self._columns("user") else "name"
        counts = {uid: (int(fav or 0), int(rated or 0), int(plays or 0)) for uid, fav, rated, plays in self._rows(
            "SELECT user_id, SUM(CASE WHEN starred THEN 1 ELSE 0 END), SUM(CASE WHEN rating > 0 THEN 1 ELSE 0 END), "
            "SUM(COALESCE(play_count, 0)) FROM annotation GROUP BY user_id")}
        lists = Counter(owner for (owner,) in self._rows("SELECT owner_id FROM playlist")) if "owner_id" in self._columns("playlist") else Counter()
        out = []
        for uid, uname in self._rows(f"SELECT id, {name} FROM user ORDER BY {name}"):  # noqa: S608 (a fixed column name)
            fav, rated, plays = counts.get(uid, (0, 0, 0))
            out.append({"id": str(uid), "name": str(uname or ""), "favourites": fav, "ratings": rated, "plays": plays,
                        "playlists": lists.get(uid, 0)})
        return out

    def songs(self) -> dict[str, NdSong]:
        cols = self._columns("media_file")
        mbid = next((c for c in ("mbz_recording_id", "mbz_track_id") if c in cols), None)
        pick = ", ".join(c if c in cols else "''" for c in ("title", "artist", "album", "album_id"))
        out = {}
        for row in self._rows(f"SELECT id, path, {pick}, {mbid or chr(39) * 2} FROM media_file"):  # noqa: S608
            sid, path, title, artist, album, album_id, mb = row
            if sid and path:
                out[str(sid)] = NdSong(str(sid), str(path), str(title or ""), str(artist or ""), str(album or ""),
                                       str(album_id or ""), str(mb or ""))
        return out

    def artists(self) -> dict[str, tuple[str, str]]:
        """Navidrome's artist ID -> (name, MusicBrainz ID)."""
        cols = self._columns("artist")
        if not cols:
            return {}
        mb = "mbz_artist_id" if "mbz_artist_id" in cols else "''"
        return {str(a): (str(n or ""), str(m or "")) for a, n, m in self._rows(f"SELECT id, name, {mb} FROM artist")}  # noqa: S608

    def annotations(self, user: str) -> list[tuple[str, str, int, float | None, bool, float | None, int]]:
        """(item ID, "media_file" / "album" / "artist", play count, last played, starred, starred at, rating)."""
        cols = self._columns("annotation")
        starred_at = "starred_at" if "starred_at" in cols else "NULL"
        return [(str(item), str(kind), int(plays or 0), when(last), bool(star), when(at), int(rating or 0))
                for item, kind, plays, last, star, at, rating in self._rows(
                    f"SELECT item_id, item_type, play_count, play_date, starred, {starred_at}, rating FROM annotation "  # noqa: S608
                    "WHERE user_id = ?", (user,))]

    def scrobbles(self, user: str) -> list[tuple[str, float]]:
        """Every play Navidrome kept (its scrobbles table, since late 2025): (song ID, when)."""
        if "submission_time" not in self._columns("scrobbles"):
            return []
        out = []
        for sid, at in self._rows("SELECT media_file_id, submission_time FROM scrobbles WHERE user_id = ?", (user,)):
            t = when(at)
            if t:
                out.append((str(sid), t))
        return out

    def playlists(self, user: str) -> list[NdPlaylist]:
        """This person's own playlists, not the smart ones (Navidrome works those out from rules)."""
        cols = self._columns("playlist")
        if not cols or "playlist_tracks" not in self.tables or "owner_id" not in cols:
            return []
        smart = "AND (rules IS NULL OR rules = '' OR rules = 'null')" if "rules" in cols else ""
        comment = "comment" if "comment" in cols else "''"
        out = []
        for pid, name, text in self._rows(f"SELECT id, name, {comment} FROM playlist WHERE owner_id = ? {smart} ORDER BY name", (user,)):  # noqa: S608
            songs = [str(s) for (s,) in self._rows(
                "SELECT media_file_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY CAST(id AS INTEGER)", (pid,))]
            out.append(NdPlaylist(str(pid), str(name or "Playlist"), str(text or ""), songs[:MAX_PLAYLIST]))
        return out

    def smart_playlists(self, user: str) -> list[tuple[str, str, str, str]]:
        """This person's smart playlists: (ID, name, comment, rules as JSON), worked out by Codetta
        from the same rules (core/smartplaylists.py)."""
        cols = self._columns("playlist")
        if not cols or "rules" not in cols or "owner_id" not in cols:
            return []
        comment = "comment" if "comment" in cols else "''"
        return [(str(pid), str(name or "Smart playlist"), str(text or ""), str(rules))
                for pid, name, text, rules in self._rows(
                    f"SELECT id, name, {comment}, rules FROM playlist WHERE owner_id = ? AND rules IS NOT NULL "  # noqa: S608
                    "AND rules != '' AND rules != 'null' ORDER BY name", (user,))]


class SongFinder:
    """Navidrome's songs -> paths in your library."""

    def __init__(self, tracks: list[tuple[str, dict]]) -> None:
        self.by_name: dict[str, list[list[str]]] = {}
        for path, _ in tracks:
            parts = path.split("/")
            self.by_name.setdefault(parts[-1], []).append(parts)
        self.tags = Matcher(tracks)

    def find(self, song: NdSong) -> str | None:
        parts = [p for p in song.path.replace("\\", "/").split("/") if p]
        if parts:
            best, best_n, tie = None, 0, False
            for cand in self.by_name.get(parts[-1], []):
                n = 0
                while n < min(len(cand), len(parts)) and cand[-1 - n] == parts[-1 - n]:
                    n += 1
                if n > best_n:
                    best, best_n, tie = cand, n, False
                elif n == best_n:
                    tie = True
            if best is not None and not tie and (best_n >= 2 or best_n == len(best)):
                return "/".join(best)  # the file name and at least the folder it's in (or its whole path)
        return self.tags.find({"track_name": song.title, "artist_name": song.artist, "release_name": song.album,
                               "additional_info": {"recording_mbid": song.mbid or None}})


@dataclass
class Plan:
    """What one person's import would bring in, worked out before anything is written."""
    marks: list[tuple[str, str, int, float | None, float | None, int | None, str]] = field(default_factory=list)
    history: list[tuple[str, float]] = field(default_factory=list)
    playlists: list[tuple[str, str, str, list[str]]] = field(default_factory=list)  # (Navidrome ID, name, comment, paths)
    smart: list[dict] = field(default_factory=list)  # smart playlists, as .nsp rules (core/smartplaylists.py)
    found: int = 0  # Navidrome's songs found in your library
    total: int = 0


SMART_FROM = "navidrome"  # a smart playlist brought in from Navidrome (its "from", in the person's list)


def plan(nd: NavidromeDB, user: str, finder: SongFinder, catalog, fps: dict[str, str]) -> Plan:
    """Everything ``user`` had in Navidrome, in Codetta's terms. ``catalog``: the music apps' catalogue
    (songs' albums, artists' IDs); ``fps``: a song's path -> its fingerprint, so a favourite follows
    the song if it moves later."""
    out = Plan()
    songs = nd.songs()
    out.total = len(songs)
    path_of: dict[str, str] = {}
    for sid, s in songs.items():
        p = finder.find(s)
        if p:
            path_of[sid] = p
    out.found = len(path_of)
    by_path = {s.path: s for s in catalog.songs.values()}
    # Navidrome's albums -> Codetta's, through the songs found in both.
    albums: dict[str, Counter] = {}
    for sid, p in path_of.items():
        song = by_path.get(p)
        if song and song.album_id and songs[sid].album_id:
            albums.setdefault(songs[sid].album_id, Counter())[song.album_id] += 1
    album_of = {nd_id: c.most_common(1)[0][0] for nd_id, c in albums.items()}
    # Navidrome's artists -> Codetta's, by MusicBrainz ID, else by a name only one artist has.
    by_mbid = {a.mbid.lower(): a.id for a in catalog.artists.values() if a.mbid}
    named: dict[str, list[str]] = {}
    for a in catalog.artists.values():
        named.setdefault(sfold(a.name), []).append(a.id)
    artist_of = {}
    for nd_id, (name, mbid) in nd.artists().items():
        if mbid and mbid.lower() in by_mbid:
            artist_of[nd_id] = by_mbid[mbid.lower()]
        elif len(named.get(sfold(name), [])) == 1:
            artist_of[nd_id] = named[sfold(name)][0]
    seen: set[tuple[str, str]] = set()
    for item, kind, plays, last, star, starred_at, rating in nd.annotations(user):
        code, key = {"media_file": ("s", path_of.get(item)), "album": ("a", album_of.get(item)),
                     "artist": ("r", artist_of.get(item))}.get(kind, ("", None))
        if not key or (code, key) in seen:
            continue
        seen.add((code, key))
        star_time = (starred_at or last or time.time()) if star else None
        if plays or star_time or rating:
            out.marks.append((code, key, plays, last, star_time, rating if 1 <= rating <= 5 else None,
                              fps.get(key, "") if code == "s" else ""))
    out.history = [(path_of[sid], at) for sid, at in nd.scrobbles(user) if sid in path_of]
    for pl in nd.playlists(user):
        paths = [path_of[s] for s in pl.songs if s in path_of]
        out.playlists.append((pl.id, pl.name, pl.comment, paths))
    from codetta.core.smartplaylists import SmartError, parse
    for nd_id, name, comment, rules in nd.smart_playlists(user):
        try:
            data = json.loads(rules)
            if isinstance(data, dict):
                data = {**data, "name": name, **({"comment": comment} if comment else {})}
            out.smart.append({"key": f"nd-{nd_id}"[:40], "rules": parse(data, name).dump(), "from": SMART_FROM})
        except (ValueError, SmartError):  # rules Codetta can't read: left out, not the whole import
            continue
    return out


def apply(p: Plan, listening) -> dict:
    """Write a plan into one person's listening, replacing what an earlier Navidrome import brought in."""
    remove(listening)
    counts = listening.import_marks(SOURCE, p.marks)
    history = listening.add_history(p.history, SOURCE, SAME_PLAY)
    taken = {pl.name.casefold() for pl in listening.playlists()}
    made: dict[str, int] = {}
    for nd_id, name, comment, paths in p.playlists:
        title = name if name.casefold() not in taken else f"{name} (from Navidrome)"
        pid = listening.create_playlist(title, paths)
        if comment:
            listening.update_playlist(pid, comment=comment)
        taken.add(title.casefold())
        made[nd_id] = pid
    listening.set_pref("navidrome_playlists", made)
    own = [d for d in (listening.pref("smart_playlists", []) or []) if isinstance(d, dict) and d.get("from") != SMART_FROM]
    listening.set_pref("smart_playlists", own + p.smart)
    return {**counts, "history": history, "playlists": len(made), "smart": len(p.smart), "found": p.found, "total": p.total}


def remove(listening) -> dict:
    """Take out everything a Navidrome import brought in (what you've changed since stays)."""
    counts = listening.remove_import(SOURCE)
    history = listening.remove_history(SOURCE)
    gone = 0
    for pid in (listening.pref("navidrome_playlists", {}) or {}).values():
        try:
            gone += bool(listening.delete_playlist(int(pid)))
        except (TypeError, ValueError):
            continue
    listening.set_pref("navidrome_playlists", {})
    smart = listening.pref("smart_playlists", []) or []
    kept = [d for d in smart if isinstance(d, dict) and d.get("from") != SMART_FROM]
    listening.set_pref("smart_playlists", kept)
    return {**counts, "history": history, "playlists": gone, "smart": len(smart) - len(kept)}


def summary(listening) -> dict:
    """What's in from Navidrome now."""
    return {**listening.imported(SOURCE), "history": listening.history_from(SOURCE),
            "playlists": sum(1 for pid in (listening.pref("navidrome_playlists", {}) or {}).values()
                             if listening.playlist(int(pid)) is not None),
            "smart": sum(1 for d in (listening.pref("smart_playlists", []) or []) if isinstance(d, dict) and d.get("from") == SMART_FROM)}
