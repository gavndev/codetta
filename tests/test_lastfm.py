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
    # The kept one went with the next (counted just after it leaves the queue, so wait for it too).
    assert wait_for(lambda: c.get("/api/lastfm").json()["sent"] == 2)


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


# ---- Bringing in a Last.fm history (core/lfimport.py) ------------------------------------------------------


def scrobble(at, title="opening", artist="Coda Tester", album="", mbid="", now=False):
    t = {"name": title, "artist": {"#text": artist, "mbid": ""}, "album": {"#text": album}, "mbid": mbid}
    if now:
        t["@attr"] = {"nowplaying": "true"}
    else:
        t["date"] = {"uts": str(at), "#text": "whenever"}
    return t


class FakeRecent:
    """A connected person's Last.fm, answering user.getRecentTracks with pages of ``page``."""

    def __init__(self, scrobbles, page=2, first=()):
        self.scrobbles, self.page, self.first = scrobbles, page, list(first)
        self.user_name = "gavlistens"
        self.asked = []

    def recent_tracks(self, page, to, limit=200):
        from codetta.core.lastfm import LastfmError
        self.asked.append((page, to))
        if self.first:
            code = self.first.pop(0)
            err = LastfmError(f"Last.fm said: {code}")
            err.code = code
            raise err
        older = [s for s in self.scrobbles if "date" not in s or int(s["date"]["uts"]) <= to]
        pages = max(1, -(-len(older) // self.page))
        chunk = older[(page - 1) * self.page: page * self.page]
        return {"recenttracks": {"track": chunk[0] if len(chunk) == 1 else chunk,
                                 "@attr": {"page": str(page), "totalPages": str(pages)}}}


def test_a_last_fm_history_comes_in_once_and_can_go_again(tmp_path):
    from codetta.core import lbimport, lfimport
    from codetta.core.listening import Listening
    tracks = [("a/1.flac", {"tags": {"title": ["One"], "artist": ["Ann"], "album": ["First"], "musicbrainz_trackid": ["aaaa-1"]}}),
              ("a/2.flac", {"tags": {"title": ["Two"], "artist": ["Ann & Bob"], "album": ["First"]}})]
    store = Listening(tmp_path / "l.sqlite3")
    store.played("a/1.flac", when=1_000_000)  # a play Codetta counted, and scrobbled itself
    lfm = FakeRecent([
        scrobble(0, "Two", "Ann", now=True),  # playing right now: not a play yet
        scrobble(1_000_020, "One", "Ann"),  # that same play
        scrobble(900_000, "Wrong title", "Somebody", mbid="AAAA-1"),  # by its MusicBrainz ID
        scrobble(800_000, "two", "Bob", album="First"),  # by title and one of its artists
        scrobble(700_000, "Not in the library", "Ann"),
    ], first=[16])  # Last.fm busy at first
    job, naps = lbimport.ImportJob(), []
    lfimport.run(job, lfm, lbimport.Matcher(tracks), store, sleep=naps.append, now=lambda: 2_000_000)
    assert (job.state, job.read, job.matched, job.added, job.oldest) == ("done", 4, 3, 2, 700_000)
    assert naps[0] == lfimport.SLOW_DOWN and lfimport.PAUSE in naps
    assert lfm.asked[1:] == [(1, 2_000_000), (2, 2_000_000), (3, 2_000_000)]  # every page up to when it started
    assert store.history_from("Last.fm") == 2 and store.marks()["s"]["a/1.flac"].plays == 1  # all-time counts stay
    again = lbimport.ImportJob()
    lfimport.run(again, FakeRecent(lfm.scrobbles), lbimport.Matcher(tracks), store, sleep=lambda s: None, now=lambda: 2_000_000)
    assert again.matched == 3 and again.added == 0  # a second import adds nothing
    assert store.remove_history("Last.fm") == 2 and len(store.play_history()) == 1


@pytest.mark.parametrize(("code", "says"), [(6, "no user called gavlistens"), (9, "Connect Last.fm again"),
                                            (16, "Last.fm said: 16")])
def test_a_last_fm_import_says_what_went_wrong(tmp_path, code, says):
    from codetta.core import lbimport, lfimport
    from codetta.core.listening import Listening
    job = lbimport.ImportJob()
    lfimport.run(job, FakeRecent([], first=[code] * 6), lbimport.Matcher([]), Listening(tmp_path / "l.sqlite3"),
                 sleep=lambda s: None)
    assert job.state == "failed" and says in job.error and job.finished


def test_last_fm_history_through_the_page(env):
    c, lfm = env["c"], env["lfm"]
    first = c.get("/api/stats/import").json()["lastfm"]
    assert first == {"available": False, "connected": False, "user_name": "", "imported": 0, "job": None}
    assert c.post("/api/stats/import", params={"source": "lastfm"}).status_code in (403, 409)  # not connected yet
    connect(c, lfm)
    now = int(time.time())
    answer = {"recenttracks": {"track": [scrobble(now - 3600), scrobble(now - 7200, "Nothing like it", "Nobody")],
                               "@attr": {"page": "1", "totalPages": "1"}}}
    real = lfm.__class__.__call__

    def with_history(self, fields):
        if fields.get("method") == "user.getRecentTracks":
            self.calls.append(dict(fields))
            assert fields["user"] == "gavlistens" and fields["sk"] == "SESSIONKEY0123456789"  # signed, with their session
            return 200, json.dumps(answer).encode()
        return real(self, fields)

    lfm.__class__.__call__ = with_history
    try:
        assert c.post("/api/stats/import", params={"source": "lastfm"}).json()["lastfm"]["available"] is True
        assert wait_for(lambda: (c.get("/api/stats/import").json()["lastfm"]["job"] or {}).get("state") == "done")
    finally:
        lfm.__class__.__call__ = real
    d = c.get("/api/stats/import").json()
    assert d["lastfm"]["imported"] == 1 and d["lastfm"]["job"]["matched"] == 1 and d["imported"] == 0  # ListenBrainz's stays apart
    assert c.get("/api/stats", params={"period": "week"}).json()["totals"]["plays"] == 1
    gone = c.delete("/api/stats/import", params={"source": "lastfm"}).json()
    assert gone["removed"] == 1 and gone["lastfm"]["imported"] == 0
    assert c.post("/api/stats/import", params={"source": "spotify"}).status_code == 422
