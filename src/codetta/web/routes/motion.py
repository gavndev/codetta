"""Animated covers (core/motioncovers.py): which one an album has, the video itself, and taking
Apple's away for an album it got wrong."""

from __future__ import annotations

import logging
import os
import threading
import urllib.parse

from fastapi import HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from codetta.core.atomicwrite import atomic_write
from codetta.core.loudness import find_ffmpeg
from codetta.core.motioncovers import MAX_VIDEO_BYTES, VIDEO_TYPES, MotionCovers, download_save, ffmpeg_save
from codetta.core.providers import http_get
from codetta.web.common import MAX_PATH_CHARS, VERSION

MAX_OWN_VIDEO = 100 * 1024 * 1024  # your own: a short loop, but a high-quality one can be big


log = logging.getLogger("codetta.motion")

FIND_START = 120  # s after startup before the library is looked through (the index is read first)
FIND_EVERY = 3600  # s between rounds: new albums are looked for within the hour


def register(app, shared) -> None:
    settings = shared.settings
    library = shared.library
    connections = shared.connections
    user_agent = f"Codetta/{VERSION} (https://github.com/gavndev/codetta)"
    ffmpeg = find_ffmpeg(settings.ffmpeg)

    def fetch_text(url: str) -> str | None:
        data = http_get(url, user_agent, accept="text/html,application/vnd.apple.mpegurl,*/*",
                        max_bytes=6 * 1024 * 1024, service="Apple Music")
        return data.decode("utf-8", "replace") if data is not None else None

    def fetch_bytes(url: str) -> bytes | None:
        return http_get(url, user_agent, accept="video/mp4,*/*", max_bytes=MAX_VIDEO_BYTES,
                        service="Apple Music", timeout=60)

    def save(url: str, dest) -> bool:
        """One MP4 over plain https; ffmpeg only for a playlist that isn't one file (Docker's ffmpeg is
        a small build that can't download, so it mustn't be needed)."""
        if download_save(fetch_text, fetch_bytes, url, dest):
            return True
        return bool(ffmpeg) and ffmpeg_save(ffmpeg, url, dest, user_agent)

    motion = MotionCovers(
        settings.config_dir / "motion-covers", lambda: connections.enabled("applemotion"),
        lambda album, artist: shared.catalogs.itunes_albums(album, artist),
        fetch_text,
        save,
    )
    app.state.motion = motion  # tests stand in for Apple here

    # Apple's animated covers for the whole library, found in the background (with the connection on), so
    # grids and lists show them without each album being opened first, and they're there next time.
    # Newest albums first; one every few seconds; again every hour for what's new.
    finder = {"stop": threading.Event(), "thread": None}

    def library_albums() -> list[tuple[str, str]]:
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001 - the library is still being read: next time
            return []
        out = []
        for a in sorted(cat.albums.values(), key=lambda a: -a.created):
            song = cat.songs.get(a.songs[0]) if a.songs else None
            tags = (song.track.get("tags") or {}) if song else {}
            first = lambda k: next((str(v).strip() for v in tags.get(k) or [] if str(v).strip()), "")  # noqa: E731
            # The same names the page asks with (album_of): so a cover found here is the one it plays.
            artist, album = first("albumartist") or first("artist"), first("album")
            if artist and album:
                out.append((artist, album))
        return list(dict.fromkeys(out))

    def find_run() -> None:
        stop = finder["stop"]
        if stop.wait(FIND_START):
            return
        while True:
            if connections.enabled("applemotion"):
                try:
                    motion.look_through(library_albums(), stop)
                except Exception:  # noqa: BLE001 - never takes Codetta down; tried again next round
                    log.exception("Looking for animated covers failed")
            if stop.wait(FIND_EVERY):
                return

    def find_start() -> None:
        if finder["thread"] and finder["thread"].is_alive():
            return
        finder["stop"].clear()
        finder["thread"] = threading.Thread(target=find_run, name="codetta-motion-finder", daemon=True)
        finder["thread"].start()

    app.state.motion_albums = library_albums  # (tests)
    app.state.motion_finder_start = find_start
    app.state.motion_finder_stop = finder["stop"].set

    def album_of(path: str) -> tuple:
        """The song's folder, and the album and artist its tags name."""
        shared.require_library()
        song = library.resolve(path)
        if not song.is_file():
            raise HTTPException(404, "That song isn't there any more")
        tags = {}
        stored = shared.lib_index.stored([path]).get(path)
        if stored:
            tags = stored[2].get("tags") or {}
        if not tags:
            try:
                tags = shared.engine.load_metadata(song).tags
            except Exception:  # noqa: BLE001 - unreadable tags: still the folder's own video
                tags = {}
        first = lambda k: next((str(v).strip() for v in tags.get(k) or [] if str(v).strip()), "")  # noqa: E731
        return song.parent, first("albumartist") or first("artist"), first("album")

    def describe(path: str, fetch: bool) -> dict:
        folder, artist, album = album_of(path)
        found = motion.find(folder, artist, album, fetch=fetch)
        removed = bool(album) and motion.removed(artist, album)
        if not found:
            return {"src": None, "source": None, "removed": removed}
        file, source = found
        try:
            st = file.stat()
        except OSError:
            return {"src": None, "source": None, "removed": removed}
        stamp = f"{st.st_mtime_ns:x}{st.st_size:x}"
        return {"src": f"/api/motion/video?path={urllib.parse.quote(path)}&v={stamp}", "source": source, "removed": removed}

    @app.get("/api/motion")
    async def motion_cover(path: str = Query(..., max_length=MAX_PATH_CHARS, description="A song, relative to the music folder"),
                           fetch: bool = Query(False, description="Look for Apple's now if it isn't kept yet (takes seconds)")) -> dict:
        """The song's album's animated cover: ``src`` to play (null: show the still cover) and where it's
        from: ``apple`` (Apple Music's, kept on this server) or ``own`` (cover.mp4 in the album folder)."""
        return await run_in_threadpool(describe, path, fetch)

    @app.get("/api/motion/video")
    def motion_video(path: str = Query(..., max_length=MAX_PATH_CHARS), v: str = Query("", max_length=40)):
        """The video itself (only ever one kept or found by ``/api/motion``; never fetched here)."""
        folder, artist, album = album_of(path)
        found = motion.find(folder, artist, album)
        if not found:
            raise HTTPException(404, "This album has no animated cover")
        file, _source = found
        kind = VIDEO_TYPES.get(file.suffix.lower(), "video/mp4")
        cache = "private, max-age=31536000, immutable" if v else "private, no-cache"
        return FileResponse(file, media_type=kind, headers={"Cache-Control": cache})

    @app.delete("/api/motion")
    def remove_motion(path: str = Query(..., max_length=MAX_PATH_CHARS)) -> dict:
        """Apple matched the wrong album: its video goes, and isn't looked for again (your own cover.mp4 stays)."""
        _folder, artist, album = album_of(path)
        if not album:
            raise HTTPException(422, "This song has no album name")
        try:
            motion.remove(artist, album)
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return describe(path, False)

    def save_own(path: str, data: bytes) -> dict:
        """The album's own animated cover, from a video someone chose: cover.mp4 (or .mov, .webm) in
        the album folder, where Codetta finds yours. One Activity entry; Undo takes it out again."""
        folder, _artist, album = album_of(path)
        folder_rel = library.relative(folder)
        if library.in_readonly_library(folder_rel):
            raise HTTPException(409, "That library is read-only.")
        if len(data) > MAX_OWN_VIDEO:
            raise HTTPException(413, f"That video is too big (max {MAX_OWN_VIDEO // (1024 * 1024)} MB). An animated cover is a few seconds long.")
        head = data[:12]
        if head[:4] == b"\x1a\x45\xdf\xa3":
            ext = ".webm"
        elif head[4:8] == b"ftyp":
            ext = ".mov" if head[8:12] == b"qt  " else ".mp4"
        else:
            raise HTTPException(422, "That isn't a video Codetta can show. Choose an MP4, MOV or WebM.")
        target = folder / f"cover{ext}"
        art_store = shared.art_store
        undo: dict[str, dict] = {}
        try:
            old = motion.own(folder)
            if old is not None and old != target:  # a cover.webm, say, would be found first: this one replaces it
                undo[library.relative(old)] = {"before": art_store.save(old.read_bytes()), "after": None}
                old.unlink()
            before = art_store.save(target.read_bytes()) if target.is_file() else None
            atomic_write(target, data)
            os.chmod(target, 0o644)  # readable by your music server and file manager, like covers
            undo[library.relative(target)] = {"before": before, "after": art_store.save(data)}
        except OSError as exc:
            raise HTTPException(500, f"Could not save the video in the album folder: {exc.strerror or exc}") from exc
        name = album or folder.name
        shared.activity.add("art", f"Added an animated cover: {name}", files=list(undo), undo={"type": "files", "files": undo},
                            changes=[{"key": "animated cover", "old": "", "new": library.relative(target)}])
        return describe(path, False)

    @app.post("/api/motion/file")
    async def upload_motion(request: Request, path: str = Query(..., max_length=MAX_PATH_CHARS, description="A song of the album")) -> dict:
        """Add your own animated cover to the song's album: the request's body is the video."""
        data = await request.body()
        return await run_in_threadpool(save_own, path, data)

    @app.put("/api/motion")
    def allow_motion(path: str = Query(..., max_length=MAX_PATH_CHARS)) -> dict:
        """Look for Apple's animated cover again, after it was removed."""
        _folder, artist, album = album_of(path)
        if album:
            motion.allow(artist, album)
        return describe(path, False)
