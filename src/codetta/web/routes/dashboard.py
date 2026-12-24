"""Codetta's numbers for a home page like Homepage: how much music, what's playing, what needs a look.

- ``GET``/``PUT /api/dashboard``: the owner's switch and key (Settings → Music apps & server → Dashboard).
- ``GET /hooks/dashboard``: the numbers, for whoever holds the key (``Authorization: Bearer …``). The
  browser's sign-in is never used, and the key opens nothing else. Flat and plain on purpose, so any
  dashboard that reads JSON can show them.

What's playing is the owner's own: what the other people here play stays theirs.
"""

from __future__ import annotations

import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from codetta.core.auth import LoginRateLimiter
from codetta.core.dashboard import DashboardStore
from codetta.core.inbox import FILED, SKIPPED
from codetta.core.subsonic import make_id
from codetta.web.common import VERSION, DashboardIn

KEEP = 30  # seconds the totals are kept: dashboards ask every few seconds, and these change slowly


def register(app, shared) -> None:
    store = DashboardStore(shared.settings.config_dir / "dashboard.json")
    limiter = LoginRateLimiter()
    kept: dict = {"at": 0.0, "totals": None}
    lock = threading.Lock()

    def settings_out() -> dict:
        return {"on": bool(store.key), "key": store.key, "path": "/hooks/dashboard"}

    @app.get("/api/dashboard")
    def get_dashboard() -> dict:
        """Whether a dashboard may read Codetta's numbers, and the key it uses."""
        return settings_out()

    @app.put("/api/dashboard")
    def put_dashboard(body: DashboardIn) -> dict:
        """Turn it on or off, or make a new key (the old one stops working)."""
        try:
            store.set(body.on, body.new_key)
        except OSError as exc:
            raise HTTPException(500, f"Could not save to the config folder: {exc}") from exc
        return settings_out()

    def totals(cat) -> dict:
        with lock:
            if kept["totals"] is None or time.monotonic() - kept["at"] > KEEP:
                with shared.inbox.lock:
                    waiting = sum(g.status not in (FILED, SKIPPED) for g in shared.inbox.groups.values())
                kept["totals"] = {
                    "songs": len(cat.songs), "albums": len(cat.albums),
                    "artists": sum(bool(a.albums) for a in cat.artists.values()),  # with music of their own, not only a guest
                    "inbox": waiting, "health": shared.health_count()}
                kept["at"] = time.monotonic()
            return kept["totals"]

    def playing(cat) -> dict:
        now = max(shared.listening.playing_now(), key=lambda p: p[2], default=None)  # the one started last
        song = cat.songs.get(make_id("s", now[1])) if now else None
        if song is None:
            return {"playing": False, "now_playing": "Nothing playing", "title": "", "artist": "", "player": ""}
        tags = song.track.get("tags") or {}
        title = (tags.get("title") or [song.path.rsplit("/", 1)[-1]])[0]
        artist = ", ".join(tags.get("artist") or [])
        return {"playing": True, "now_playing": f"{artist} - {title}" if artist else title, "title": title, "artist": artist, "player": now[0]}

    @app.get("/hooks/dashboard")
    def dashboard(request: Request):
        """The numbers. The right key always works; wrong ones are counted against the address."""
        auth = request.headers.get("authorization", "")
        if not store.opens(auth[7:].strip() if auth[:7].lower() == "bearer " else ""):
            address = request.client.host if request.client else "unknown"
            wait = limiter.retry_after(address)
            if wait:
                return JSONResponse(status_code=429, content={"detail": f"Too many wrong keys. Try again in {wait} seconds."},
                                    headers={"Retry-After": str(wait)})
            limiter.failed(address)
            return JSONResponse(status_code=401, content={"detail": "Use the dashboard key from Codetta's Settings → Music apps & server → Dashboard."})
        shared.require_library()
        cat = shared.music_catalog.get()
        return {**totals(cat), **playing(cat), "version": VERSION}
