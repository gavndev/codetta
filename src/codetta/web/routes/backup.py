"""Settings → Backup: download a backup of Codetta's settings and listening, or restore one
(core/backup.py). The owner's only: a backup holds every account and connection key."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from codetta.core import backup, configversion
from codetta.web.common import VERSION

log = logging.getLogger("codetta")

MAX_UPLOAD = 2 * 1024 ** 3


def _exec_restart() -> None:
    """Start Codetta again in the same process (same PID, so Docker doesn't see it stop): the
    staged restore is put in place first thing at startup."""
    time.sleep(1.0)  # the answer reaches the page first
    log.info("Restarting to finish restoring your backup")
    try:
        if getattr(sys, "frozen", False):  # the desktop app
            os.execv(sys.executable, sys.argv)
        os.execv(sys.executable, [sys.executable, *sys.argv])
    except OSError as exc:
        log.error("Couldn't restart by itself (%s). Restart Codetta to finish restoring your backup.", exc)


restart = _exec_restart  # tests stand in for this


def register(app, shared) -> None:
    config_dir = shared.settings.config_dir

    def status() -> dict:
        return {"pending": backup.pending(config_dir), "last_restore": backup.last_restore(config_dir)}

    @app.get("/api/backup")
    def backup_status() -> dict:
        """A backup waiting to be restored, and the last restore."""
        return status()

    @app.get("/api/backup/download")
    def backup_download() -> FileResponse:
        """A backup of everything that makes this Codetta yours (see core/backup.py), as a .zip."""
        folder = config_dir / configversion.BACKUPS
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f".download-{os.getpid()}-{time.time_ns()}.zip"
        try:
            backup.make(config_dir, out, VERSION)
        except (backup.BackupError, OSError) as exc:
            out.unlink(missing_ok=True)
            raise HTTPException(500, f"Couldn't make the backup: {exc}") from None
        name = f"codetta-backup-{time.strftime('%Y-%m-%d')}.zip"
        return FileResponse(out, media_type="application/zip", filename=name,
                            headers={"Cache-Control": "no-store"}, background=BackgroundTask(out.unlink, missing_ok=True))

    @app.put("/api/backup/restore")
    async def backup_upload(request: Request) -> dict:
        """A backup to restore (the request body): checked and unpacked, ready for POST to restore it."""
        upload = config_dir / "restore-upload.zip"
        size = 0
        upload.unlink(missing_ok=True)
        upload.touch(mode=0o600)
        out = await asyncio.to_thread(open, upload, "wb")
        try:
            try:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "That file is bigger than any Codetta backup should be.")
                    await asyncio.to_thread(out.write, chunk)
            finally:
                out.close()
            current = configversion.read_version(config_dir) or configversion.CURRENT
            try:
                await asyncio.to_thread(backup.stage, upload, config_dir, max(current, configversion.CURRENT))
            except backup.BackupError as exc:
                raise HTTPException(422, str(exc)) from None
        finally:
            upload.unlink(missing_ok=True)
        return status()

    @app.delete("/api/backup/restore")
    def backup_cancel() -> dict:
        backup.cancel(config_dir)
        return status()

    @app.post("/api/backup/restore")
    def backup_restore() -> dict:
        """Restore the uploaded backup: Codetta restarts and puts it in place before anything else."""
        try:
            backup.mark_ready(config_dir)
        except backup.BackupError as exc:
            raise HTTPException(409, str(exc)) from None
        threading.Thread(target=restart, name="restore-restart", daemon=True).start()
        return {**status(), "restarting": True}
