"""Popular songs: which songs on an album most people play, for the star beside them in Home.

From ListenBrainz's public listening counts, looked up by each song's MusicBrainz recording ID (one
request per album: ``POST /1/popularity/recording``). An album whose songs mostly have no IDs asks
Deezer instead: the album found by its name and artist, and each song's ``rank`` (Deezer's chart).

What's popular is relative to the album, as Apple Music shows it: its most played few (about a third,
five at most), and only those played at least a quarter as much as its biggest song. A single or a
two-song release gets no stars. Answers are kept for a month (a failed lookup for a day), so an album
is asked about once in a long while, and never while nobody opens it.
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from codetta.core.atomicwrite import atomic_write

LB_URL = "https://api.listenbrainz.org/1/popularity/recording"
DEEZER = "https://api.deezer.com"
KEEP = 30 * 86400
KEEP_FAILED = 86400
MAX_ALBUMS = 20000
BATCH = 100
_MBID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@dataclass(frozen=True)
class Song:
    path: str
    mbid: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    number: int = 0
    disc: int = 1


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").casefold()
    text = re.sub(r"\s*[(\[].*?[)\]]", "", text)  # (Remastered), [Live]…
    return re.sub(r"[^\w]+", " ", "".join(c for c in text if not unicodedata.combining(c))).strip()


def pick(counts: dict[str, float], songs: int) -> list[str]:
    """The album's popular songs from each song's count (paths, most popular first)."""
    ranked = sorted(((c, p) for p, c in counts.items() if c and c > 0), key=lambda x: (-x[0], x[1]))
    if songs < 3 or len(ranked) < 2:
        return []
    top = ranked[0][0]
    k = max(1, min(5, round(songs * 0.3)))
    return [p for c, p in ranked[:k] if c >= top * 0.25]


class Popularity:
    def __init__(self, file: Path, post_json: Callable[[str, object], object] | None,
                 get_json: Callable[[str], object] | None) -> None:
        self.file = file
        self.post_json = post_json
        self.get_json = get_json
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        try:
            data = json.loads(file.read_text("utf-8"))
            self._albums: dict[str, dict] = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            self._albums = {}

    def _save(self) -> None:
        if len(self._albums) > MAX_ALBUMS:  # the longest unasked go first
            for k in sorted(self._albums, key=lambda k: self._albums[k].get("at", 0))[:len(self._albums) - MAX_ALBUMS]:
                del self._albums[k]
        try:
            atomic_write(self.file, json.dumps(self._albums, separators=(",", ":")))
        except OSError:
            pass

    @staticmethod
    def signature(songs: list[Song]) -> str:
        return "|".join(sorted(f"{s.path}:{s.mbid}" for s in songs))

    def known(self, key: str, songs: list[Song]) -> list[str] | None:
        """The popular songs if they're known and fresh, else None."""
        with self._lock:
            hit = self._albums.get(key)
        if not hit or hit.get("sig") != self.signature(songs):
            return None
        if time.time() - hit.get("at", 0) > (KEEP if hit.get("counts") else KEEP_FAILED):
            return None
        return pick(hit.get("counts") or {}, len(songs))

    def album(self, key: str, songs: list[Song], listenbrainz: bool, deezer: bool) -> list[str]:
        """The popular songs on an album, looked up (and kept) when they aren't known yet."""
        got = self.known(key, songs)
        if got is not None:
            return got
        with self._lock:
            if key in self._busy:  # asked twice at once: the first answers
                return []
            self._busy.add(key)
        try:
            counts, source = {}, ""
            with_ids = [s for s in songs if _MBID.match(s.mbid.lower())]
            if listenbrainz and self.post_json and len(with_ids) * 2 >= len(songs):
                counts, source = self._listenbrainz(with_ids), "listenbrainz"
            if not counts and deezer and self.get_json:
                counts, source = self._deezer(songs), "deezer"
            with self._lock:
                self._albums[key] = {"at": time.time(), "sig": self.signature(songs), "counts": counts, "source": source}
                self._save()
            return pick(counts, len(songs))
        finally:
            with self._lock:
                self._busy.discard(key)

    def _listenbrainz(self, songs: list[Song]) -> dict[str, float]:
        out: dict[str, float] = {}
        by_mbid: dict[str, list[str]] = {}
        for s in songs:
            by_mbid.setdefault(s.mbid.lower(), []).append(s.path)
        ids = list(by_mbid)
        for i in range(0, len(ids), BATCH):
            try:
                answer = self.post_json(LB_URL, {"recording_mbids": ids[i:i + BATCH]})
            except Exception:  # noqa: BLE001 - offline, busy: no stars for now, asked again tomorrow
                return {}
            for item in answer if isinstance(answer, list) else []:
                if not isinstance(item, dict):
                    continue
                n = item.get("total_listen_count")
                for path in by_mbid.get(str(item.get("recording_mbid") or "").lower(), []):
                    if isinstance(n, (int, float)) and n > 0:
                        out[path] = float(n)
        return out

    def _deezer(self, songs: list[Song]) -> dict[str, float]:
        first = songs[0]
        if not first.album or not first.artist:
            return {}
        q = urllib.parse.quote(f'artist:"{first.artist}" album:"{first.album}"')
        try:
            found = self.get_json(f"{DEEZER}/search/album?q={q}&limit=10") or {}
            same = [a for a in found.get("data", []) if isinstance(a, dict) and a.get("id")
                    and fold(str(a.get("title", ""))) == fold(first.album)
                    and fold(str((a.get("artist") or {}).get("name", ""))) == fold(first.artist)]
            # The exact title first ("Record", not "Record (Deluxe)"), then the same title give or take brackets.
            album = next((a for a in same if str(a.get("title", "")).casefold() == first.album.casefold()), same[0] if same else None)
            if not album:
                return {}
            tracks = (self.get_json(f"{DEEZER}/album/{int(album['id'])}/tracks?limit=300") or {}).get("data", [])
        except Exception:  # noqa: BLE001
            return {}
        by_title: dict[str, float] = {}
        by_place: dict[tuple[int, int], float] = {}
        for t in tracks if isinstance(tracks, list) else []:
            if not isinstance(t, dict) or not isinstance(t.get("rank"), (int, float)):
                continue
            by_title.setdefault(fold(str(t.get("title_short") or t.get("title") or "")), float(t["rank"]))
            if t.get("track_position"):
                by_place[(int(t.get("disk_number") or 1), int(t["track_position"]))] = float(t["rank"])
        out = {}
        for s in songs:
            n = by_title.get(fold(s.title)) or by_place.get((s.disc, s.number))
            if n:
                out[s.path] = n
        return out


def song_of(path: str, tags: dict) -> Song:
    def first(k: str) -> str:
        v = tags.get(k) or []
        return str(v[0]) if v else ""

    def num(k: str) -> int:
        m = re.match(r"\s*(\d+)", first(k))
        return int(m.group(1)) if m else 0

    return Song(path, first("musicbrainz_trackid").strip(), first("title"), first("albumartist") or first("artist"),
                first("album"), num("tracknumber"), num("discnumber") or 1)


__all__ = ["Popularity", "Song", "pick", "song_of"]
