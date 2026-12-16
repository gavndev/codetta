"""Moving from Navidrome (core/ndimport.py): upload a copy of its database, pick whose it is, and
their favourites, ratings, play counts, playlists and play history come into your own Codetta.
Each person brings in their own, into their own listening."""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
from pathlib import Path

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from codetta.core import ndimport
from codetta.core.people import current_person

MAX_UPLOAD = 4 * 1024 ** 3  # a big library's navidrome.db is a few hundred MB
KEEP_UPLOAD = 6 * 3600  # s: an upload left unused is removed after this


class NavidromeImportIn(BaseModel):
    user: str = Field(..., max_length=200, description="Whose things to bring in: their ID in Navidrome")


def register(app, shared) -> None:
    folder = shared.settings.config_dir / "navidrome-upload"

    def upload_file() -> Path:
        """This person's uploaded copy (one at a time)."""
        who = hashlib.sha256((current_person.get() or "owner").encode()).hexdigest()[:16]
        return folder / f"{who}.db"

    def tidy() -> None:
        """Copies nobody went on with are removed after a while."""
        try:
            for f in folder.iterdir():
                if f.is_file() and time.time() - f.stat().st_mtime > KEEP_UPLOAD:
                    f.unlink(missing_ok=True)
        except OSError:
            pass

    def read_users(path: Path) -> list[dict]:
        try:
            nd = ndimport.NavidromeDB(path)
        except ndimport.NavidromeError as exc:
            raise HTTPException(422, str(exc)) from None
        try:
            return nd.users()
        except ndimport.NavidromeError as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            nd.close()

    def status() -> dict:
        tidy()
        f = upload_file()
        pending = None
        if f.is_file():
            try:
                pending = {"users": read_users(f), "size": f.stat().st_size}
            except HTTPException:
                f.unlink(missing_ok=True)
        return {"imported": ndimport.summary(shared.listening), "pending": pending}

    @app.get("/api/navidrome")
    def navidrome_status() -> dict:
        """What's in from Navidrome, and an uploaded copy waiting for "whose is it?"."""
        return status()

    @app.put("/api/navidrome/upload")
    async def navidrome_upload(request: Request) -> dict:
        """A copy of Navidrome's database (the request body). Kept until it's brought in or removed."""
        shared.require_library()
        folder.mkdir(parents=True, exist_ok=True)
        target = upload_file()
        tmp = target.with_suffix(".part")
        size = 0
        out = await asyncio.to_thread(open, tmp, "wb")
        try:
            try:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "That file is bigger than any Navidrome database should be.")
                    await asyncio.to_thread(out.write, chunk)
            finally:
                out.close()
            if not size:
                raise HTTPException(422, "That file is empty.")
            await asyncio.to_thread(os.replace, tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        try:
            users = await asyncio.to_thread(read_users, target)
        except HTTPException:
            target.unlink(missing_ok=True)
            raise
        if not users:
            target.unlink(missing_ok=True)
            raise HTTPException(422, "There's nobody in that Navidrome database.")
        return {**status(), "pending": {"users": users, "size": size}}

    @app.delete("/api/navidrome/upload")
    def navidrome_forget_upload() -> dict:
        upload_file().unlink(missing_ok=True)
        return status()

    @app.post("/api/navidrome/import")
    def navidrome_import(body: NavidromeImportIn) -> dict:
        """Bring in one Navidrome user's things, into this person's own listening. Again, it replaces
        what the last import brought in."""
        shared.require_library()
        f = upload_file()
        if not f.is_file():
            raise HTTPException(409, "Upload Navidrome's database first.")
        try:
            cat = shared.music_catalog.get()
        except Exception:  # noqa: BLE001 - the library is still being read
            raise HTTPException(503, "Codetta is still reading your library. Try again in a minute.") from None
        tracks = [(s.path, s.track) for s in cat.songs.values()]
        fps = {s.path: s.fp for s in cat.songs.values() if s.fp}
        try:
            nd = ndimport.NavidromeDB(f)
        except ndimport.NavidromeError as exc:
            raise HTTPException(422, str(exc)) from None
        try:
            if body.user not in {u["id"] for u in nd.users()}:
                raise HTTPException(422, "There's nobody with that ID in this Navidrome database.")
            plan = ndimport.plan(nd, body.user, ndimport.SongFinder(tracks), cat, fps)
        except ndimport.NavidromeError as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            nd.close()
        result = ndimport.apply(plan, shared.listening)
        f.unlink(missing_ok=True)
        return {**status(), "result": result}

    @app.delete("/api/navidrome")
    def navidrome_remove() -> dict:
        """Take out everything brought in from Navidrome (what you've changed since stays)."""
        return {**status(), "removed": ndimport.remove(shared.listening)}
