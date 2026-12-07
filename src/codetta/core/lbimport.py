"""Bring in your ListenBrainz history, so Stats (and Mixes) know your listening from before Codetta
kept it.

Your listens are read page by page from ListenBrainz (``/1/user/<name>/listens``, newest first, 1,000
at a time, as fast as ListenBrainz allows: it says with every answer how many requests are left, and
the import only waits when they run out, or when asked to slow down). Each is matched to
a song in your library, by its MusicBrainz recording ID when it has one, else by title and artist
(album to choose between versions). Only matched listens are kept, in the play history only: the
all-time play counts music apps see are left as they are, since those plays were counted when they
happened. A listen already in the history (the same song within ``SAME_PLAY`` seconds, usually one
Codetta sent to ListenBrainz itself) isn't added twice. Imported plays are marked
``client = "ListenBrainz"``, so they can all be taken out again in one go.

Runs once per person on a background thread; ``ImportJob.status`` says how far it got.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field

from codetta.core.listenbrainz import API

CLIENT = "ListenBrainz"
PAGE = 1000  # ListenBrainz's most per request
SAME_PLAY = 900  # s: a listen this close to a play of the same song is that play
PAUSE = 1.0  # s between pages, only when ListenBrainz didn't say how many requests are left
SLOW_DOWN = 15.0  # s after "too many requests"
MAX_PAGES = 1000  # a million listens: a safety stop, not a real limit

Get = Callable[[str, dict], tuple]  # (url, headers) -> (status, body) or (status, body, answer's headers)


def wait_for(info: dict) -> float | None:
    """How long to wait before the next page, from ListenBrainz's rate limit headers
    (``x-ratelimit-remaining`` requests left, a fresh lot in ``x-ratelimit-reset-in`` seconds). None when
    it didn't say."""
    try:
        left, again = int(info["x-ratelimit-remaining"]), float(info["x-ratelimit-reset-in"])
    except (KeyError, TypeError, ValueError):
        return None
    return min(max(again, 0.0) + 0.5, 60.0) if left <= 1 else 0.0


@dataclass
class ImportJob:
    state: str = "idle"  # idle, running, done, failed
    read: int = 0  # listens read from ListenBrainz
    matched: int = 0
    added: int = 0  # new to the history (matched, and not there already)
    oldest: float | None = None  # the oldest listen read so far
    error: str = ""
    started: float = 0.0
    finished: float = 0.0
    stop: threading.Event = field(default_factory=threading.Event, repr=False)

    def out(self) -> dict:
        return {"state": self.state, "read": self.read, "matched": self.matched, "added": self.added,
                "oldest": self.oldest, "error": self.error, "started": self.started, "finished": self.finished}


class Matcher:
    """A ListenBrainz listen -> a library path (or None)."""

    def __init__(self, tracks: list[tuple[str, dict]]) -> None:
        from codetta.core.playlistfiles import SongMatcher

        self.by_mbid: dict[str, str] = {}
        for path, track in tracks:
            for mbid in (track.get("tags") or {}).get("musicbrainz_trackid") or []:
                self.by_mbid.setdefault(str(mbid).strip().lower(), path)
        self.songs = SongMatcher(tracks)

    def find(self, meta: dict) -> str | None:
        extra = meta.get("additional_info") or {}
        mapped = meta.get("mbid_mapping") or {}
        for mbid in (extra.get("recording_mbid"), mapped.get("recording_mbid")):
            if mbid and str(mbid).lower() in self.by_mbid:
                return self.by_mbid[str(mbid).lower()]
        title, artist = str(meta.get("track_name") or ""), str(meta.get("artist_name") or "")
        if not title or not artist:
            return None
        return self.songs.find(title, artist, str(meta.get("release_name") or ""))


def listens_url(user: str, max_ts: int | None) -> str:
    q = {"count": PAGE, **({"max_ts": max_ts} if max_ts else {})}
    return f"{API}/user/{urllib.parse.quote(user, safe='')}/listens?{urllib.parse.urlencode(q)}"


def run(job: ImportJob, user: str, token: str, get: Get, matcher: Matcher, listening,
        sleep: Callable[[float], None] = time.sleep) -> None:
    """Read every listen and add the matched ones to ``listening``'s history (see the module note)."""
    job.state, job.started, job.error = "running", time.time(), ""
    headers = {"Authorization": f"Token {token}"} if token else {}
    max_ts: int | None = None
    try:
        for _ in range(MAX_PAGES):
            if job.stop.is_set():
                break
            status, body, *rest = get(listens_url(user, max_ts), headers)
            info = rest[0] if rest and isinstance(rest[0], dict) else {}
            if status == 429:
                sleep(wait_for(info) or SLOW_DOWN)
                continue
            if status == 404:
                raise RuntimeError(f"ListenBrainz has no user called {user}.")
            if status in (401, 403):
                raise RuntimeError("ListenBrainz didn't accept your token. Check it in Settings → Listening.")
            if status != 200:
                raise RuntimeError(f"ListenBrainz answered {status}. Try again later.")
            try:
                listens = (json.loads(body).get("payload") or {}).get("listens") or []
            except (ValueError, AttributeError):
                raise RuntimeError("ListenBrainz sent something that wasn't a list of listens.") from None
            if not listens:
                break
            found = []
            for x in listens:
                at = x.get("listened_at") if isinstance(x, dict) else None
                if not isinstance(at, (int, float)):
                    continue
                job.read += 1
                job.oldest = at if job.oldest is None else min(job.oldest, at)
                path = matcher.find(x.get("track_metadata") or {})
                if path:
                    found.append((path, float(at)))
            job.matched += len(found)
            job.added += listening.add_history(found, CLIENT, SAME_PLAY)
            oldest = min((int(x["listened_at"]) for x in listens if isinstance(x, dict) and isinstance(x.get("listened_at"), (int, float))),
                         default=None)
            if oldest is None or (max_ts is not None and oldest >= max_ts):
                break  # no progress: stop rather than loop
            max_ts = oldest
            if len(listens) < PAGE:
                break
            pause = wait_for(info)
            if pause is None or pause > 0:
                sleep(PAUSE if pause is None else pause)
        job.state = "done"
    except Exception as exc:  # noqa: BLE001 - shown in Stats; what was added stays
        job.state, job.error = "failed", str(exc) or "Something went wrong."
    finally:
        job.finished = time.time()
