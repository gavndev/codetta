"""Last.fm scrobbling, with Last.fm itself stood in for: connecting an account (approve on last.fm,
then come back), what a scrobble sends and how it's signed, and the per-album choices (send to
Last.fm, send to ListenBrainz, count here)."""

import hashlib
import json
import time
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from codetta.core.lastfm import sign
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

KEY, SECRET = "a1" * 16, "b2" * 16
SONG = "Coda Tester/Fixture Album/01.flac"


class FakeLastfm:
    """Answers like ws.audioscrobbler.com. ``approved``: the person said yes on last.fm."""

    def __init__(self):
        self.calls: list[dict] = []
        self.approved = False
        self.down = False  # Last.fm busy: scrobbles get "try again later"

    def __call__(self, fields: dict):
        self.calls.append(dict(fields))
        given = fields.pop("api_sig", "")
        if given != sign(fields, SECRET):
            return 200, json.dumps({"error": 13, "message": "Invalid method signature supplied"}).encode()
        m = fields["method"]
        if m == "auth.getToken":
            return 200, b'{"token": "tok123"}'
        if m == "auth.getSession":
            if not self.approved:
                return 200, b'{"error": 14, "message": "This token has not been authorized"}'
            return 200, b'{"session": {"name": "gavlistens", "key": "SESSIONKEY0123456789", "subscriber": 0}}'
        if m == "track.scrobble" and self.down:
            return 503, b'{"error": 16, "message": "Temporarily unavailable"}'
        if m in ("track.scrobble", "track.updateNowPlaying"):
            if fields.get("sk") != "SESSIONKEY0123456789":
                return 200, b'{"error": 9, "message": "Invalid session key"}'
            return 200, b'{"scrobbles": {"@attr": {"accepted": 1, "ignored": 0}}}'
        return 200, b'{"error": 3, "message": "Invalid method"}'

    def sent(self, method: str) -> list[dict]:
        return [c for c in self.calls if c.get("method") == method]


def wait_for(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def env(album_dir, tmp_path, monkeypatch):  # noqa: F811
    import codetta.core.lastfm as mod
    monkeypatch.setattr(mod, "MIN_SECONDS", 0)  # the test songs are a second long
    lfm = FakeLastfm()
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"), lastfm_post=lfm)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        assert wait_for(lambda: c.get("/api/search", params={"q": "opening"}).json().get("tracks"))
        yield {"c": c, "lfm": lfm, "app": app, "config": tmp_path / "config"}


def connect(c, lfm):
    c.put("/api/connections", json={"enabled": {"lastfm": True}})
    assert c.put("/api/lastfm/app", json={"key": KEY, "secret": SECRET}).json()["has_app"] is True
    url = c.post("/api/lastfm/connect").json()["url"]
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert url.startswith("https://www.last.fm/api/auth/") and q == {"api_key": [KEY], "token": ["tok123"]}
    lfm.approved = True
    out = c.post("/api/lastfm/finish").json()
    assert out["connected"] is True and out["user_name"] == "gavlistens"


def test_signature_is_last_fms_own_scheme():
    fields = {"method": "auth.getSession", "api_key": "k", "token": "t", "format": "json"}
    want = hashlib.md5(b"api_keykmethodauth.getSessiontokentS").hexdigest()
    assert sign(fields, "S") == want  # sorted names and values, no "format", then the secret


def test_nothing_goes_to_last_fm_until_its_connection_is_on(env):
    c, lfm = env["c"], env["lfm"]
    assert c.get("/api/lastfm").json()["enabled"] is False
    assert c.put("/api/lastfm/app", json={"key": KEY, "secret": SECRET}).status_code == 200  # saving the key sends nothing
    assert c.post("/api/lastfm/connect").status_code in (403, 409)
    assert lfm.calls == []


def test_connecting_needs_the_key_and_the_persons_yes(env):
    c, lfm = env["c"], env["lfm"]
    c.put("/api/connections", json={"enabled": {"lastfm": True}})
    assert c.post("/api/lastfm/connect").status_code == 409  # no API key yet
    assert c.put("/api/lastfm/app", json={"key": "short", "secret": SECRET}).status_code == 422
    c.put("/api/lastfm/app", json={"key": KEY, "secret": SECRET})
    assert c.post("/api/lastfm/connect").json()["waiting"] is True
    r = c.post("/api/lastfm/finish")  # not approved on last.fm yet
    assert r.status_code == 409 and "Approve" in r.json()["detail"]
    lfm.approved = True
    assert c.post("/api/lastfm/finish").json()["connected"] is True
    # The secret and the session key never come back to the page, and stay owner-only on disk.
    for r in (c.get("/api/lastfm"), c.get("/api/yours/scrobble")):
        assert SECRET not in r.text and "SESSIONKEY" not in r.text
    for name in ("lastfm-app.json", "lastfm.json"):
        assert (env["config"] / name).stat().st_mode & 0o077 == 0


def test_a_play_is_scrobbled_with_its_details(env):
    c, lfm = env["c"], env["lfm"]
    connect(c, lfm)
    assert c.post("/api/played", json={"path": SONG}).status_code == 200
    assert wait_for(lambda: lfm.sent("track.scrobble"))
    sent = lfm.sent("track.scrobble")[0]
    assert sent["sk"] == "SESSIONKEY0123456789" and sent["api_key"] == KEY
    assert sent["artist[0]"] and sent["track[0]"] and int(sent["timestamp[0]"]) > 0
    assert c.get("/api/lastfm").json()["sent"] == 1


def test_each_album_chooses_where_its_plays_go(env):
    c, lfm = env["c"], env["lfm"]
    connect(c, lfm)
    assert wait_for(lambda: c.get("/api/yours/album-of", params={"path": "Coda Tester/Fixture Album"}).json().get("id"))
    album = c.get("/api/yours/album-of", params={"path": "Coda Tester/Fixture Album"}).json()["id"]
    out = c.get("/api/yours/scrobble").json()
    assert out["services"] == {"listenbrainz": False, "lastfm": True}
    out = c.put("/api/yours/scrobble", json={"album": album, "lastfm": False, "count": False}).json()
    assert out["lastfm_quiet"] == [album] and out["uncounted"] == [album] and out["quiet"] == []  # ListenBrainz untouched
    c.post("/api/played", json={"path": SONG})
    time.sleep(0.4)
    assert not lfm.sent("track.scrobble")  # kept out of Last.fm
    assert not c.get("/api/yours", params={"view": "most"}).json()["tracks"]  # and not counted here
    out = c.put("/api/yours/scrobble", json={"album": album, "lastfm": True, "count": True}).json()
    assert out["lastfm_quiet"] == [] and out["uncounted"] == []
    c.post("/api/played", json={"path": SONG})
    assert wait_for(lambda: lfm.sent("track.scrobble"))
    assert c.get("/api/yours", params={"view": "most"}).json()["tracks"]


def test_a_scrobble_that_cant_go_yet_is_kept_and_sent_later(env):
    c, lfm = env["c"], env["lfm"]
    connect(c, lfm)
    lfm.down = True
    c.post("/api/played", json={"path": SONG})
    assert wait_for(lambda: c.get("/api/lastfm").json()["pending"] == 1)
    lfm.down = False
    c.post("/api/played", json={"path": SONG})
    assert wait_for(lambda: c.get("/api/lastfm").json()["pending"] == 0)
    assert c.get("/api/lastfm").json()["sent"] == 2  # the kept one went with the next


def test_disconnecting_stops_scrobbling(env):
    c, lfm = env["c"], env["lfm"]
    connect(c, lfm)
    assert c.delete("/api/lastfm").json()["connected"] is False
    c.post("/api/played", json={"path": SONG})
    time.sleep(0.3)
    assert not lfm.sent("track.scrobble")


def test_a_song_under_30_seconds_isnt_a_scrobble(env, monkeypatch):
    import codetta.core.lastfm as mod
    c, lfm = env["c"], env["lfm"]
    connect(c, lfm)
    monkeypatch.setattr(mod, "MIN_SECONDS", 30)  # Last.fm's own rule; the test song is a second long
    c.post("/api/played", json={"path": SONG})
    time.sleep(0.3)
    assert not lfm.sent("track.scrobble")
