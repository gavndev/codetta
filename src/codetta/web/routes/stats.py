"""Stats: your listening in numbers (core/stats.py), and bringing in your ListenBrainz history
(core/lbimport.py). Each person sees only their own."""

from __future__ import annotations

import threading
import time
from functools import partial

from fastapi import HTTPException, Query

from codetta.core import lbimport
from codetta.core.listenbrainz import ListenBrainzError, http_get
from codetta.core.people import current_person
from codetta.core.stats import PERIODS, SongInfo, summarize

IMPORT_BYTES = 20_000_000  # one page of 1,000 listens is a few MB at most


def song_infos(cat) -> dict[str, SongInfo]:
    """What Stats needs to know about every song, from the music apps' catalogue."""
    from codetta.core.subsonic import _all, _first
    from codetta.core.suggest import credit_names

    out: dict[str, SongInfo] = {}
    for s in cat.songs.values():
        tags = s.track.get("tags") or {}
        album = cat.albums.get(s.album_id)
        names: list[str] = []
        for credit in _all(tags, "artist") or ([album.artist] if album and album.artist else []):
            parts = credit_names(credit)
            for n in (parts[:-1] if len(parts) > 1 else parts):  # each name, not the whole "A & B" again
                if n and n not in names:
                    names.append(n)
        cover_hash = ""
        if album and album.cover:
            first = next((cat.songs[x] for x in album.songs if cat.songs[x].path == album.cover), None)
            cover_hash = ((first.track.get("art") or {}).get("hash") or "") if first else ""
        out[s.path] = SongInfo(
            title=_first(tags, "title") or s.path.rsplit("/", 1)[-1].rsplit(".", 1)[0],
            artists=tuple(names) or ("Unknown artist",),
            album=album.name if album else "", album_id=album.id if album else "",
            album_artist=album.artist if album else "",
            genres=tuple(dict.fromkeys(g for g in _all(tags, "genre") if g)),
            duration=float(s.track.get("duration") or 0), cover=album.cover if album and album.cover else "",
            cover_hash=cover_hash)
    return out


def register(app, shared) -> None:
    settings = shared.settings
    cache: dict = {"cat": None, "infos": {}, "tracks": {}}
    cache_lock = threading.Lock()
    jobs: dict[str, lbimport.ImportJob] = {}
    jobs_lock = threading.Lock()
    fake = shared.listenbrainz_post  # tests
    get = (lambda url, headers: fake(url, headers, None)) if fake else partial(http_get, timeout=30, limit=IMPORT_BYTES)

    def infos(cat) -> dict[str, SongInfo]:
        with cache_lock:
            if cache["cat"] is not cat:
                cache.update(cat=cat, infos=song_infos(cat), tracks={x.path: x.track for x in cat.songs.values()})
            return cache["infos"]

    def who() -> str:
        return current_person.get() or ""

    def import_out() -> dict:
        job = jobs.get(who())
        lb = shared.scrobbler
        return {"available": bool(lb.token) and shared.lb_enabled(), "has_token": bool(lb.token),
                "user_name": lb.user_name, "imported": shared.listening.history_from(lbimport.CLIENT),
                "job": job.out() if job else None}

    @app.get("/api/stats")
    def get_stats(period: str = Query("month", max_length=10), tz: int = Query(0, ge=-900, le=900)) -> dict:
        """This person's listening for a week, month, year or all time. ``tz``: their clock's minutes
        east of UTC, so "at 11 pm" and "on Monday" are theirs."""
        if period not in PERIODS:
            raise HTTPException(422, "period is week, month, year or all")
        shared.require_library()
        from codetta.core.artists import top_folders
        try:
            cat = shared.music_catalog.get()
            songs = infos(cat)
        except Exception:  # noqa: BLE001 - no catalogue yet (still reading the library)
            songs = {}
        folders = top_folders(settings.music_dir)
        out = summarize(shared.listening.play_history(), songs, time.time(), period, tz, folders)
        for song in out["top_songs"]:  # the whole song, so the page can play it like any other row
            song["track"] = {**cache["tracks"].get(song["path"], {}), "path": song["path"]}
        return {**out, "import": import_out()}

    @app.post("/api/stats/import")
    def start_import() -> dict:
        """Bring in this person's ListenBrainz history, in the background (GET /api/stats/import: how far)."""
        if not shared.lb_enabled():
            shared.require_connection("listenbrainz")
        lb = shared.scrobbler
        if not lb.token:
            raise HTTPException(409, "Add your ListenBrainz token in Settings → Listening first.")
        if not lb.user_name:
            try:
                lb.validate()
            except ListenBrainzError as exc:
                raise HTTPException(409, str(exc)) from None
        pid = who()
        with jobs_lock:
            if pid in jobs and jobs[pid].state == "running":
                return import_out()
            job = jobs[pid] = lbimport.ImportJob(state="running", started=time.time())
        store = shared.listening_hub.get(current_person.get())  # this person's, fixed now: the thread has no sign-in
        cat = shared.music_catalog.get()
        matcher = lbimport.Matcher([(s.path, s.track) for s in cat.songs.values()])
        user, token = lb.user_name, lb.token
        threading.Thread(target=lbimport.run, name="listenbrainz-import", daemon=True,
                         args=(job, user, token, get, matcher, store)).start()
        return import_out()

    @app.get("/api/stats/import")
    def import_status() -> dict:
        return import_out()

    @app.delete("/api/stats/import")
    def remove_import() -> dict:
        """Take every play brought in from ListenBrainz back out (plays Codetta counted itself stay)."""
        job = jobs.get(who())
        if job and job.state == "running":
            job.stop.set()
            for _ in range(50):
                if job.state != "running":
                    break
                time.sleep(0.1)
        removed = shared.listening.remove_history(lbimport.CLIENT)
        with jobs_lock:
            jobs.pop(who(), None)
        return {**import_out(), "removed": removed}
