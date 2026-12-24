"""Codetta's numbers for a home page (routes/dashboard.py): the right numbers, and a key that opens nothing else."""

import json
import shutil
import stat

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import PASSWORD
from tests.test_yours import wait_for_index


@pytest.fixture
def client(tmp_path):
    d = tmp_path / "music" / "Northern Lights" / "Quiet Harbour"
    d.mkdir(parents=True)
    for n in (1, 2):
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / f"0{n}.flac")
        MetadataEngine().update_tags(d / f"0{n}.flac", {"title": f"Song {n}", "artist": ["Northern Lights", "A Guest"], "albumartist": "Northern Lights",
                                                        "album": "Quiet Harbour", "tracknumber": str(n)})
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        wait_for_index(c, 2)
        yield c


def ask(c, key):
    return TestClient(c.app).get("/hooks/dashboard", headers={"Authorization": f"Bearer {key}"} if key else {})


def test_the_numbers(client):
    key = client.put("/api/dashboard", json={"on": True}).json()["key"]
    d = ask(client, key).json()
    assert (d["songs"], d["albums"], d["artists"], d["inbox"]) == (2, 1, 1, 0)  # a guest isn't an artist of yours
    assert d["health"] == client.get("/api/library-health/summary").json()["count"]
    assert d["playing"] is False and d["now_playing"] == "Nothing playing"
    path = "Northern Lights/Quiet Harbour/02.flac"
    client.put("/api/queue", json={"paths": [path], "current": 0, "device": "Codetta on Mac", "playing": True})
    d = ask(client, key).json()
    assert d["playing"] is True and d["now_playing"].startswith("Northern Lights") and d["now_playing"].endswith(" - Song 2")
    assert d["title"] == "Song 2" and d["player"] == "Codetta on Mac"


def test_the_key_opens_only_the_numbers(client, tmp_path):
    c, anon = client, TestClient(client.app)
    assert c.get("/api/dashboard").json()["on"] is False
    assert ask(c, "").status_code == 401 and ask(c, "anything").status_code == 401  # off: nothing gets in
    key = c.put("/api/dashboard", json={"on": True}).json()["key"]
    assert len(key) >= 32 and stat.S_IMODE((tmp_path / "config" / "dashboard.json").stat().st_mode) == 0o600
    assert ask(c, key).status_code == 200
    assert c.get("/hooks/dashboard").status_code == 401  # signed in, but without the key: the session is never used here
    # Not a way into anything else, music apps' access included.
    c.put("/api/subsonic", json={"enabled": True})
    bearer = {"Authorization": f"Bearer {key}"}
    for path in ("/api/browse?path=", "/api/yours", "/api/dashboard", "/api/subsonic"):
        assert anon.get(path, headers=bearer).status_code == 401
    assert anon.post("/hooks/heard", json={"title": "x"}, headers=bearer).status_code == 401
    assert anon.get("/rest/ping", params={"apiKey": key, "f": "json"}).json()["subsonic-response"]["status"] == "failed"
    # Nor do the app's passwords open it.
    assert ask(c, c.get("/api/subsonic").json()["password"]).status_code == 401
    # Switched on again it keeps its key; a new one, or off, ends the old one.
    assert c.put("/api/dashboard", json={"on": True}).json()["key"] == key
    fresh = c.put("/api/dashboard", json={"on": True, "new_key": True}).json()["key"]
    assert fresh != key and ask(c, key).status_code in (401, 429) and ask(c, fresh).status_code == 200
    c.put("/api/dashboard", json={"on": False})
    assert ask(c, fresh).status_code in (401, 429)
    assert json.loads((tmp_path / "config" / "dashboard.json").read_text()) == {"key": ""}


def test_wrong_keys_are_counted_but_never_lock_the_right_one_out(client):
    key = client.put("/api/dashboard", json={"on": True}).json()["key"]
    codes = [ask(client, "wrong").status_code for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429
    assert ask(client, key).status_code == 200  # a dashboard fixed after a while works at once


def test_only_the_owner_has_the_switch_and_nobody_elses_songs_show(client):
    key = client.put("/api/dashboard", json={"on": True}).json()["key"]
    client.post("/api/people", json={"username": "sam", "password": "correct horse 2", "manager": True})
    sam = TestClient(client.app)
    assert sam.post("/api/auth/login", json={"username": "sam", "password": "correct horse 2"}).status_code == 200
    assert sam.get("/api/dashboard").status_code == 403 and sam.put("/api/dashboard", json={"on": False}).status_code == 403
    assert sam.put("/api/queue", json={"paths": ["Northern Lights/Quiet Harbour/01.flac"], "current": 0, "device": "Phone", "playing": True}).status_code == 200
    assert ask(client, key).json()["playing"] is False
