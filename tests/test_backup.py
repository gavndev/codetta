"""Backup and restore (core/backup.py, routes/backup.py): what goes in a backup and what doesn't,
the checks a restore makes before anything changes, and a whole round trip: back up, change things,
restore, and everything is as it was, with the settings from before kept aside."""

import io
import json
import sqlite3
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from codetta.core import backup, configversion
from codetta.core.listening import Listening
from codetta.web.app import Settings, create_app
from codetta.web.routes import backup as backup_routes
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

SONG = "Coda Tester/Fixture Album/01.flac"


def config_folder(root):
    c = root / "config"
    (c / "people" / "p1").mkdir(parents=True)
    (c / "presets").mkdir()
    (c / "cover-cache").mkdir()
    (c / "deleted" / "@x").mkdir(parents=True)
    (c / "auth.json").write_text('{"username": "owner"}')
    (c / "sessions.json").write_text('{"secret": "sessions"}')
    (c / "connections.json").write_text("{}")
    (c / "activity.jsonl").write_text("{}\n")
    (c / "presets" / "mine.json").write_text("{}")
    (c / "cover-cache" / "big.jpg").write_bytes(b"x" * 100)
    (c / "deleted" / "@x" / "song.flac").write_bytes(b"x")
    (c / "config-version.json").write_text(json.dumps({"version": configversion.CURRENT}))
    for db in (c / "listening.sqlite3", c / "people" / "p1" / "listening.sqlite3"):
        store = Listening(db)
        store.star("s", ["a.flac"])
        store.close()
    (c / "listening.sqlite3-wal").write_bytes(b"")
    return c


def test_a_backup_has_your_settings_and_listening_and_nothing_else(tmp_path):
    c = config_folder(tmp_path)
    out = tmp_path / "b.zip"
    manifest = backup.make(c, out, "9.9.9")
    names = set(zipfile.ZipFile(out).namelist())
    assert names == {"codetta-backup.json", "auth.json", "connections.json", "config-version.json", "listening.sqlite3",
                     "people/p1/listening.sqlite3", "presets/mine.json"}
    assert manifest["app_version"] == "9.9.9" and manifest["files"] == 6 and manifest["config_version"] == configversion.CURRENT
    with zipfile.ZipFile(out) as z:  # a whole database, read as SQLite reads it
        (tmp_path / "copy.sqlite3").write_bytes(z.read("listening.sqlite3"))
    assert Listening(tmp_path / "copy.sqlite3").marks()["s"]["a.flac"].starred


def zip_of(files: dict, manifest: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if manifest is not False:
            z.writestr("codetta-backup.json", json.dumps(manifest or {"format": 1, "config_version": 1, "app_version": "x"}))
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.mark.parametrize(("data", "says"), [
    (b"not a zip", "isn't a .zip"),
    (zip_of({"auth.json": "{}"}, manifest=False), "no codetta-backup.json"),
    (zip_of({}, {"format": 2}), "format this Codetta doesn't know"),
    (zip_of({}, {"format": 1, "config_version": 999, "app_version": "9.0"}), r"newer Codetta \(9\.0\)"),
    (zip_of({"../escape.json": "{}"}), "won't restore"),
    (zip_of({"/etc/passwd": "x"}), "won't restore"),
    (zip_of({"sessions.json": "{}"}), "won't restore"),  # never a session from elsewhere
    (zip_of({"deleted/@x/song.flac": "x"}), "won't restore"),  # nor this server's own files
    (zip_of({"listening.sqlite3": "not a database"}), "damaged"),
])
def test_a_restore_refuses_anything_it_shouldnt_put_in_place(tmp_path, data, says):
    c = config_folder(tmp_path)
    upload = tmp_path / "up.zip"
    upload.write_bytes(data)
    with pytest.raises(backup.BackupError, match=says):
        backup.stage(upload, c, configversion.CURRENT)
    assert not (c / backup.PENDING).exists()


def test_a_link_inside_a_backup_is_refused(tmp_path):
    c = config_folder(tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("codetta-backup.json", json.dumps({"format": 1, "config_version": 1}))
        info = zipfile.ZipInfo("presets/link.json")
        info.external_attr = 0o120777 << 16  # a symbolic link
        z.writestr(info, "/etc/passwd")
    (tmp_path / "up.zip").write_bytes(buf.getvalue())
    with pytest.raises(backup.BackupError, match="won't restore"):
        backup.stage(tmp_path / "up.zip", c, configversion.CURRENT)


def test_a_restore_keeps_what_isnt_in_backups_and_puts_the_rest_aside(tmp_path):
    c = config_folder(tmp_path)
    backup.make(c, tmp_path / "b.zip", "1.0")
    (c / "connections.json").write_text('{"changed": true}')
    (c / "lidarr.json").write_text("{}")  # set up after the backup: it goes, as the backup has none
    backup.stage(tmp_path / "b.zip", c, configversion.CURRENT)
    assert backup.apply_pending(c) is None  # not until it's confirmed
    backup.mark_ready(c)
    done = backup.apply_pending(c)
    assert done["app_version"] == "1.0" and backup.last_restore(c)["previous"] == done["previous"]
    assert (c / "connections.json").read_text() == "{}" and not (c / "lidarr.json").exists()
    assert not (c / "sessions.json").exists() and not (c / "listening.sqlite3-wal").exists()  # everyone signs in again
    assert (c / "cover-cache" / "big.jpg").exists() and (c / "deleted" / "@x" / "song.flac").exists()  # this server's own
    assert (c / "activity.jsonl").exists() and not (c / backup.PENDING).exists()
    before = c / "backups" / done["previous"]
    assert json.loads((before / "connections.json").read_text()) == {"changed": True} and (before / "sessions.json").exists()


def test_a_backup_without_an_account_keeps_this_ones(tmp_path):
    c = config_folder(tmp_path)
    (tmp_path / "up.zip").write_bytes(zip_of({"connections.json": "{}"}))
    assert backup.stage(tmp_path / "up.zip", c, configversion.CURRENT)["has_account"] is False
    backup.mark_ready(c)
    backup.apply_pending(c)
    assert (c / "auth.json").read_text() == '{"username": "owner"}'  # never left open to whoever comes first


@pytest.fixture
def restarts(monkeypatch):
    calls = []
    monkeypatch.setattr(backup_routes, "restart", lambda: calls.append(time.time()))
    return calls


def start(album_dir, tmp_path):  # noqa: F811
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    c = TestClient(app)
    c.__enter__()
    return c


def test_backup_and_restore_through_the_page(album_dir, tmp_path, restarts):  # noqa: F811
    c = start(album_dir, tmp_path)
    try:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.post("/api/yours/star", json={"paths": [SONG]})
        assert c.get("/api/backup").json() == {"pending": None, "last_restore": None}
        r = c.get("/api/backup/download")
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        assert 'filename="codetta-backup-' in r.headers["content-disposition"]
        saved = r.content
        assert not list((tmp_path / "config" / "backups").glob(".download-*"))  # the made file is cleaned up

        c.post("/api/yours/star", json={"paths": [SONG], "on": False})  # changed since the backup
        c.post("/api/playlists", json={"name": "After the backup", "paths": [SONG]})
        bad = c.put("/api/backup/restore", content=b"nope")
        assert bad.status_code == 422 and c.get("/api/backup").json()["pending"] is None
        up = c.put("/api/backup/restore", content=saved).json()
        assert up["pending"]["format"] == 1 and up["pending"]["files"] >= 3
        assert c.delete("/api/backup/restore").json()["pending"] is None  # changed your mind
        assert c.post("/api/backup/restore").status_code == 409 and restarts == []
        c.put("/api/backup/restore", content=saved)
        assert c.post("/api/backup/restore").json()["restarting"] is True and len(restarts) == 1
    finally:
        c.__exit__(None, None, None)

    c = start(album_dir, tmp_path)  # Codetta starting again, as the restart does
    try:
        assert c.get("/api/yours").status_code == 401  # everyone signs in again
        assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
        yours = c.get("/api/yours").json()
        assert yours["starred"] == 1 and yours["playlists"] == []  # as it was when the backup was made
        assert c.get("/api/backup").json()["last_restore"]["previous"].startswith("before-restore-")
    finally:
        c.__exit__(None, None, None)
    with sqlite3.connect(next((tmp_path / "config" / "backups").glob("before-restore-*")) / "listening.sqlite3") as db:
        assert db.execute("SELECT name FROM playlists").fetchall() == [("After the backup",)]  # kept aside, not lost
