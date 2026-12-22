"""Settings → Listening → Favourites in sync: each person links their own Navidrome account, and their
favourites are kept the same there and here (core/favsync.py). The owner sets the server's address; a
listener only adds their sign-in, so Codetta never calls an address a listener typed."""

from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel, Field

from codetta.core.favsync import FavouriteSync
from codetta.core.mediaserver import ServerError
from codetta.core.people import current_person


class FavSyncIn(BaseModel):
    url: str = Field("", max_length=500, description="The server's address (the owner's to set)")
    username: str = Field(..., min_length=1, max_length=200)
    password: str = Field("", max_length=500, description="Empty: the one already saved")


class FavSyncAnswerIn(BaseModel):
    remove: bool = Field(..., description="true: take them away on the other side too; false: keep everything")


def register(app, shared) -> None:
    people, store = shared.people, shared.media_server.store

    def library():
        if shared.lib_index.status().scanning:
            return None  # songs not read yet would look gone
        return shared.music_catalog.get()

    sync = FavouriteSync(
        folder_of=lambda pid: people.data_dir(pid) if pid else shared.settings.config_dir,
        listening_of=lambda pid: shared.listening_hub.get(pid),
        ids=lambda: [p.id for p in people.list()],
        catalog=library,
        server_url=lambda: store.get("url") if store.kind == "subsonic" else "",
        request=shared.media_server.request)
    app.state.favourite_sync = sync
    shared.share(favourite_sync=sync)
    who = lambda: current_person.get() or ""  # noqa: E731

    @app.get("/api/navidrome/sync")
    def favourite_sync_status() -> dict:
        """How this person's sync is doing. The password is never sent back."""
        return sync.status(who())

    @app.put("/api/navidrome/sync")
    def link_favourites(body: FavSyncIn) -> dict:
        """Link an account (checked first) and start syncing."""
        me = who()
        if me and body.url:
            raise HTTPException(403, "Only the owner sets the server's address.")
        if not me and not body.url.strip() or me and not sync.url():
            raise HTTPException(422, "Add Navidrome's address first." if not me else "The owner hasn't added a Navidrome address yet.")
        try:
            sync.link(me, body.url, body.username.strip(), body.password)
        except ServerError as exc:
            raise HTTPException(422, str(exc)) from None
        return sync.status(me)

    @app.delete("/api/navidrome/sync")
    def unlink_favourites() -> dict:
        """Stop, and forget the sign-in. Every favourite stays where it is."""
        sync.account(who()).unlink()
        return sync.status(who())

    @app.post("/api/navidrome/sync/now")
    def sync_favourites_now() -> dict:
        sync.now(who())
        return sync.status(who())

    @app.post("/api/navidrome/sync/answer")
    def answer_held_sync(body: FavSyncAnswerIn) -> dict:
        """Many favourites went at once on one side: were they meant to?"""
        if not sync.account(who()).held:
            raise HTTPException(409, "There's nothing waiting for an answer.")
        sync.resolve(who(), body.remove)
        return sync.status(who())
