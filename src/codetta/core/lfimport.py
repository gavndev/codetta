"""Bring in your Last.fm history, so Stats, Mixes and Wrapped know your listening from before Codetta
kept it. The same as the ListenBrainz import (core/lbimport.py), reading Last.fm instead.

Your scrobbles are read page by page with user.getRecentTracks (200 at a time, newest first, up to
the moment the import started, so new scrobbles meanwhile don't shift the pages). Each is matched to
a song in your library, by its MusicBrainz recording ID when Last.fm has one, else by title and
artist (album to choose between versions). Only matched scrobbles are kept, in the play history
only: the all-time play counts music apps see stay as they were. A scrobble already in the history
(the same song within ``SAME_PLAY`` seconds: one Codetta sent to Last.fm itself, or the same play
brought in from ListenBrainz) isn't added twice. Imported plays are marked ``client = "Last.fm"``,
so they can all be taken out again in one go.

Needs the person's Last.fm account connected (Settings → Listening), and the owner's API key.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from codetta.core.lastfm import TRY_LATER, LastfmError
from codetta.core.lbimport import SAME_PLAY, ImportJob, Matcher

CLIENT = "Last.fm"
PAGE = 200  # Last.fm's most per request
PAUSE = 0.25  # s between pages: Last.fm asks for no more than about five calls a second
SLOW_DOWN = 15.0  # s after "busy" or "too many requests"
RETRIES = 5  # in a row, before giving up on a busy Last.fm
MAX_PAGES = 10_000  # two million scrobbles: a safety stop, not a real limit


def _text(x) -> str:
    """Last.fm gives names as {"#text": "Name", "mbid": "…"}, or now and then as plain text."""
    return str((x.get("#text") if isinstance(x, dict) else x) or "").strip()


def as_listen(t: dict) -> tuple[int, dict] | None:
    """A scrobble from Last.fm -> (when, the details as ListenBrainz gives them), or None for the song
    playing right now and anything without a time."""
    if not isinstance(t, dict) or (t.get("@attr") or {}).get("nowplaying"):
        return None
    try:
        at = int((t.get("date") or {}).get("uts"))
    except (TypeError, ValueError):
        return None
    return at, {"track_name": _text(t.get("name")), "artist_name": _text(t.get("artist")),
                "release_name": _text(t.get("album")),
                "additional_info": {"recording_mbid": str(t.get("mbid") or "").strip() or None}}


def run(job: ImportJob, lastfm, matcher: Matcher, listening, sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time) -> None:
    """Read every scrobble and add the matched ones to ``listening``'s history (see the module note).
    ``lastfm``: the person's LastfmScrobbler."""
    job.state, job.started, job.error = "running", time.time(), ""
    to = int(now())
    page, pages, busy = 1, 1, 0
    try:
        while page <= min(pages, MAX_PAGES):
            if job.stop.is_set():
                break
            try:
                data = lastfm.recent_tracks(page, to, PAGE)
            except LastfmError as exc:
                code = getattr(exc, "code", None)
                if (code in TRY_LATER or code is None and "reach" in str(exc)) and busy < RETRIES:
                    busy += 1
                    sleep(SLOW_DOWN)
                    continue
                if code == 6:
                    raise RuntimeError(f"Last.fm has no user called {lastfm.user_name}.") from None
                if code in (4, 9, 10, 14, 15, 26):
                    raise RuntimeError("Last.fm stopped taking Codetta's sign-in. Connect Last.fm again in Settings → Listening.") from None
                raise RuntimeError(str(exc)) from None
            busy = 0
            recent = data.get("recenttracks") if isinstance(data, dict) else None
            if not isinstance(recent, dict):
                raise RuntimeError("Last.fm sent something that wasn't a list of scrobbles.")
            try:
                pages = int((recent.get("@attr") or {}).get("totalPages") or 0)
            except (TypeError, ValueError):
                pages = 0
            tracks = recent.get("track") or []
            if isinstance(tracks, dict):  # a page of one comes as the scrobble itself
                tracks = [tracks]
            found = []
            for t in tracks:
                listen = as_listen(t)
                if listen is None:
                    continue
                at, meta = listen
                job.read += 1
                job.oldest = at if job.oldest is None else min(job.oldest, at)
                path = matcher.find(meta)
                if path:
                    found.append((path, float(at)))
            job.matched += len(found)
            job.added += listening.add_history(found, CLIENT, SAME_PLAY)
            if not tracks:
                break
            page += 1
            if page <= pages:
                sleep(PAUSE)
        job.state = "done"
    except Exception as exc:  # noqa: BLE001 - shown in Stats; what was added stays
        job.state, job.error = "failed", str(exc) or "Something went wrong."
    finally:
        job.finished = time.time()
