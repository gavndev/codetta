"""Backup and restore: everything that makes a Codetta yours, in one file, and back again.

A backup is a .zip of the config folder's settings and data: your account and everyone in your
household, their favourites, plays, playlists and mixes (``listening.sqlite3``, each person's own in
``people/``), connections and keys, presets, the inbox, when each album was added, and so on. Not in
it: what Codetta makes again by itself or what belongs to this server's files (picture caches, the
search index, Recently deleted, the covers kept for undo, Activity, the settings backups), and
sign-in sessions. SQLite databases are copied with SQLite's own backup, so a backup taken while
music plays is whole. ``codetta-backup.json`` inside says what made it.

A backup holds the keys and passwords of your connections, so only the owner can make or restore one.

Restoring happens in two steps. The upload is checked (it must be a Codetta backup, from this
version of Codetta or an older one, with nothing that would land outside the config folder, and
every database must pass SQLite's own check) and unpacked into ``restore-pending/``. Then, when you
confirm, Codetta restarts, and before anything else opens its files (``apply_pending``, called first
thing at startup) the current settings move to ``backups/before-restore-<when>/`` and the backup's take
their place. Everyone signs in again. A backup from an older Codetta is then upgraded like any older
settings folder (core/configversion.py).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from codetta.core import configversion
from codetta.core.atomicwrite import atomic_write

log = logging.getLogger("codetta")

MANIFEST = "codetta-backup.json"
FORMAT = 1
PENDING = "restore-pending"
READY = ".ready"
RESTORED = "restored.json"  # what the last restore was, for Settings to say
# Never in a backup, and never replaced by a restore: made again when needed, or about this server's
# own files (Recently deleted, undo, Activity), or the backups themselves.
KEEP = frozenset({
    "backups", "cover-cache", "artist-art", "mix-covers", "motion-covers", "deleted", "undo-art", "replaced",
    "navidrome-upload", PENDING, "library-index.sqlite3", "musicbrainz-refresh.sqlite3", "activity.jsonl",
    "artist-info.json", RESTORED, "restore-upload.zip",
})
RESET = frozenset({"sessions.json"})  # not in a backup; a restore ends every session (the accounts may differ)
SKIP_SUFFIXES = ("-wal", "-shm", "-journal", ".part", ".tmp")
MAX_FILES = 100_000
MAX_UNPACKED = 4 * 1024 ** 3  # all of it, unpacked: a safety stop for a file built to fill the disk


class BackupError(Exception):
    pass


def _wanted(rel: PurePosixPath) -> bool:
    top = rel.parts[0]
    return (top not in KEEP and top not in RESET and not any(p.startswith(".") for p in rel.parts)
            and not rel.name.endswith(SKIP_SUFFIXES))


def _files(config_dir: Path):
    """Every file a backup takes, as (path on disk, name inside the backup)."""
    for root, dirs, files in os.walk(config_dir):
        here = Path(root)
        rel_dir = here.relative_to(config_dir)
        dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink() and _wanted(PurePosixPath(*(rel_dir / d).parts)))
        for name in sorted(files):
            path = here / name
            rel = PurePosixPath(*(rel_dir / name).parts)
            if path.is_symlink() or not path.is_file() or not _wanted(rel):
                continue
            yield path, rel.as_posix()


def _copy_db(src: Path, dest: Path) -> None:
    """A whole copy of a database that may be in use (SQLite's online backup)."""
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    b = sqlite3.connect(dest)
    try:
        a.backup(b)
        b.execute("PRAGMA journal_mode = DELETE")  # one self-contained file, with no write-ahead log to go with it
    finally:
        b.close()
        a.close()


def make(config_dir: Path, out: Path, app_version: str) -> dict:
    """Write a backup of ``config_dir`` to ``out`` (a .zip). Its manifest."""
    people = 0
    try:
        people = len((json.loads((config_dir / "people.json").read_text("utf-8")) or {}).get("people") or [])
    except (OSError, ValueError, AttributeError):
        pass
    manifest = {"format": FORMAT, "app_version": app_version, "config_version": configversion.read_version(config_dir),
                "made": time.time(), "people": people, "files": 0}
    out.touch(mode=0o600)  # it holds every account and key
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path, name in _files(config_dir):
            if name.endswith(".sqlite3"):
                copy = Path(tmp) / "db.sqlite3"
                copy.unlink(missing_ok=True)
                try:
                    _copy_db(path, copy)
                except sqlite3.DatabaseError as exc:
                    raise BackupError(f"Couldn't copy {name}: {exc}") from None
                z.write(copy, name)
            else:
                z.write(path, name)
            manifest["files"] += 1
        z.writestr(MANIFEST, json.dumps(manifest, indent=2))
    return manifest


@dataclass
class Checked:
    manifest: dict
    names: list[str]


def check(upload: Path, current_config_version: int) -> Checked:
    """Is this a Codetta backup this Codetta can restore? Its manifest and the files in it, or BackupError."""
    try:
        z = zipfile.ZipFile(upload)
    except (zipfile.BadZipFile, OSError):
        raise BackupError("That isn't a Codetta backup (it isn't a .zip file).") from None
    with z:
        try:
            manifest = json.loads(z.read(MANIFEST))
        except (KeyError, ValueError):
            raise BackupError("That isn't a Codetta backup: there's no codetta-backup.json inside.") from None
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise BackupError("That backup is in a format this Codetta doesn't know. Update Codetta, then try again.")
        made_with = manifest.get("config_version")
        if isinstance(made_with, int) and made_with > current_config_version:
            raise BackupError(f"That backup was made by a newer Codetta ({manifest.get('app_version', '?')}). "
                              "Update this Codetta first, then restore it.")
        names, total = [], 0
        infos = z.infolist()
        if len(infos) > MAX_FILES:
            raise BackupError("That backup has far more files in it than any Codetta backup should.")
        for info in infos:
            name = info.filename
            if name == MANIFEST or info.is_dir():
                continue
            rel = PurePosixPath(name)
            if (not name or "\\" in name or "\x00" in name or rel.is_absolute() or ".." in rel.parts
                    or not _wanted(rel) or (info.external_attr >> 16) & 0o170000 == 0o120000):  # no links either
                raise BackupError(f"That backup has a file Codetta won't restore: {name[:120]}")
            total += info.file_size
            if total > MAX_UNPACKED:
                raise BackupError("That backup would unpack to far more than any Codetta backup should.")
            names.append(name)
    return Checked(manifest, names)


def _private(path, flags):
    """Opener for files with accounts and keys in them: readable only by Codetta's own user from the start."""
    return os.open(path, flags, 0o600)


def keep_private(config_dir: Path) -> None:
    """The settings files hold password hashes and connection keys. Codetta writes them readable only by its
    own user, but restoring a backup used to leave them open to everyone on the server: close those again."""
    if os.name == "nt":
        return
    for path in (*config_dir.glob("*.json"), *config_dir.glob("people/*/*.json")):
        try:
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode) and mode & 0o077:
                os.chmod(path, 0o600)
        except OSError:
            continue  # someone else's file, or a read-only folder: as it was


def stage(upload: Path, config_dir: Path, current_config_version: int) -> dict:
    """Check the upload and unpack it into ``restore-pending/``, ready for ``apply_pending`` at the
    next start. Its manifest, with what it holds."""
    checked = check(upload, current_config_version)
    pending = config_dir / PENDING
    shutil.rmtree(pending, ignore_errors=True)
    pending.mkdir(parents=True, mode=0o700)
    try:
        with zipfile.ZipFile(upload) as z:
            for name in checked.names:
                dest = pending.joinpath(*PurePosixPath(name).parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, open(dest, "xb", opener=_private) as out:
                    written = 0
                    while chunk := src.read(1024 * 1024):
                        written += len(chunk)
                        if written > MAX_UNPACKED:
                            raise BackupError("That backup would unpack to far more than any Codetta backup should.")
                        out.write(chunk)
        for db in pending.rglob("*.sqlite3"):
            try:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
                try:
                    ok = con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                finally:
                    con.close()
            except sqlite3.DatabaseError:
                ok = False
            if not ok:
                raise BackupError(f"{db.relative_to(pending).as_posix()} in that backup is damaged, so it can't be restored.")
        for leftover in [*pending.rglob("*-wal"), *pending.rglob("*-shm")]:  # made by the check itself
            leftover.unlink(missing_ok=True)
        (pending / MANIFEST).write_text(json.dumps(checked.manifest), "utf-8")
    except (BackupError, OSError, zipfile.BadZipFile, KeyError) as exc:
        shutil.rmtree(pending, ignore_errors=True)
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Couldn't unpack that backup: {exc}") from None
    return {**checked.manifest, "has_account": (pending / "auth.json").is_file()}


def pending(config_dir: Path) -> dict | None:
    """The backup waiting to be restored, if any (its manifest)."""
    try:
        return json.loads((config_dir / PENDING / MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def cancel(config_dir: Path) -> None:
    shutil.rmtree(config_dir / PENDING, ignore_errors=True)


def mark_ready(config_dir: Path) -> None:
    """Restore at the next start."""
    if pending(config_dir) is None:
        raise BackupError("Upload a backup first.")
    (config_dir / PENDING / READY).write_text(str(time.time()), "utf-8")


def apply_pending(config_dir: Path) -> dict | None:
    """At startup, before anything opens the config folder's files: if a restore is ready, move the
    current settings to ``backups/before-restore-<when>/`` and put the backup's in their place. What
    was restored, or None."""
    src = config_dir / PENDING
    if not (src / READY).is_file():
        return None
    manifest = pending(config_dir) or {}
    keep = config_dir / configversion.BACKUPS / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}"
    keep.mkdir(parents=True, exist_ok=True)
    has_account = (src / "auth.json").is_file()
    for item in sorted(config_dir.iterdir()):
        name = item.name
        base = name.removesuffix("-wal").removesuffix("-shm")
        if name in KEEP or base in KEEP or name.startswith("."):
            continue  # (a kept database keeps its write-ahead log too)
        if name == "auth.json" and not has_account:
            continue  # a backup without an account keeps this one: never leave Codetta open to anyone
        shutil.move(str(item), str(keep / name))
    for item in sorted(src.iterdir()):
        if item.name in (READY, MANIFEST):
            continue
        shutil.move(str(item), str(config_dir / item.name))
    shutil.rmtree(src, ignore_errors=True)
    done = {"restored": time.time(), "made": manifest.get("made"), "app_version": manifest.get("app_version"),
            "previous": keep.name}
    atomic_write(config_dir / RESTORED, json.dumps(done), private=True)
    log.info("Restored your settings from a backup made %s by Codetta %s. The ones before are in %s",
             time.strftime("%Y-%m-%d", time.localtime(manifest.get("made") or 0)), manifest.get("app_version"), keep)
    return done


def last_restore(config_dir: Path) -> dict | None:
    try:
        return json.loads((config_dir / RESTORED).read_text("utf-8"))
    except (OSError, ValueError):
        return None
