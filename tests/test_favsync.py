"""Favourites kept the same in Codetta and Navidrome (core/favsync.py), against a stand-in server."""

import json
import shutil
import stat
import time
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from codetta.core import favsync
from codetta.core.engine import MetadataEngine
from codetta.core.mediaserver import ServerError
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import PASSWORD

SONGS = [("Alpha", "Dawn", 1), ("Alpha", "Dusk", 2), ("Alpha", "Noon", 3), ("Beta", "Rain", 1), ("Beta", "Snow", 2)]
URL = "http://navidrome:4533"


def rel(album, title, n):
    return f"Band/{album}/0{n} {title}.flac"


def wait_for_index(c, n):
    """Until the library knows exactly ``n`` songs."""
    index = c.app.state.lib_index if hasattr(c.app.state, "lib_index") else None
    for _ in range(200):
        if len(c.get("/api/yours", params={"view": "songs"}).json().get("tracks", [])) == n and not (index and index.status().scanning):
            return
        time.sleep(0.05)
    raise AssertionError("the library wasn't read in time")


class Navidrome:
    """The parts of the Subsonic API the sync uses, with an account per person."""

    def __init__(self):
        self.songs = {f"s{i}": {"id": f"s{i}", "title": t, "artist": "Band", "album": al, "albumId": f"al-{al}", "path": f"/data/{rel(al, t, n)}"}
                      for i, (al, t, n) in enumerate(SONGS)}
        self.users = {"gav": "pw", "sam": "pw2"}
        self.stars = {u: {} for u in self.users}  # user -> {(kind, id): iso time}
        self.down = False
        self.calls = []

    def star(self, user, kind, nd, at="2024-05-01T12:00:00Z"):
        self.stars[user][kind, nd] = at

    def __call__(self, method, url, headers, body):
        if self.down:
            raise ServerError("Couldn't reach the server: down")
        u = urllib.parse.urlsplit(url)
        assert u.scheme + "://" + u.netloc == URL, url
        name, q = u.path.rsplit("/", 1)[1], {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        self.calls.append(name)
        assert "pw" not in q.values()  # never the password itself
        from hashlib import md5
        if q["u"] not in self.users or q["t"] != md5((self.users[q["u"]] + q["s"]).encode()).hexdigest():
            return self.out(error=(40, "Wrong username or password"))
        mine = self.stars[q["u"]]
        mark = lambda kind, x: x | ({"starred": mine[kind, x["id"]]} if (kind, x["id"]) in mine else {})  # noqa: E731
        albums = {f"al-{a}": {"id": f"al-{a}", "name": a, "artist": "Band"} for a in {s["album"] for s in self.songs.values()}}
        artists = {"ar-1": {"id": "ar-1", "name": "Band"}} if self.songs else {}
        what = {"s": self.songs, "a": albums, "r": artists}
        if name == "ping":
            return self.out()
        if name == "getStarred2":
            return self.out(starred2={n: [mark(k, x) for i, x in what[k].items() if (k, i) in mine] for k, n in favsync.LISTS.items()})
        if name == "search3":
            hit = lambda x: q["query"].casefold() in (x.get("title") or x.get("name")).casefold()  # noqa: E731
            return self.out(searchResult3={n: [mark(k, x) for x in what[k].values() if hit(x)][:int(q[f"{n}Count"])] for k, n in favsync.LISTS.items()})
        if name in ("getSong", "getAlbum", "getArtist"):
            kind = {"getSong": "s", "getAlbum": "a", "getArtist": "r"}[name]
            if q["id"] not in what[kind]:
                return self.out(error=(70, "Data not found"))
            x = mark(kind, what[kind][q["id"]])
            if kind == "a":
                x = x | {"song": [s for s in self.songs.values() if s["albumId"] == q["id"]]}
            return self.out(**{favsync.LISTS[kind]: x})
        if name in ("star", "unstar"):
            [(kind, nd)] = [(k, q[p]) for k, p in favsync.STAR_PARAM.items() if p in q]
            if name == "star":
                mine[kind, nd] = "2025-01-01T00:00:00Z"
            else:
                mine.pop((kind, nd), None)
            return self.out()
        raise AssertionError(name)

    @staticmethod
    def out(error=None, **more):
        r = {"status": "failed", "error": {"code": error[0], "message": error[1]}} if error else {"status": "ok", "type": "navidrome", **more}
        return 200, json.dumps({"subsonic-response": r}).encode()


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine, music = MetadataEngine(), tmp_path / "music"
    for album, title, n in SONGS:
        f = music / rel(album, title, n)
        f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": title, "artist": "Band", "albumartist": "Band", "album": album, "tracknumber": str(n)})
    nd = Navidrome()
    monkeypatch.setattr(favsync.FavouriteSync, "start", lambda self: None)  # synced by hand here, one step at a time
    app = create_app(Settings(music_dir=music, config_dir=tmp_path / "config"), server_request=nd)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        wait_for_index(c, len(SONGS))
        c.nd, c.music, c.config, c.engine = nd, music, tmp_path / "config", engine
        c.fav = app.state.favourite_sync
        yield c


def link(c, user="gav", password="pw", url=URL):
    return c.put("/api/navidrome/sync", json={"url": url, "username": user, "password": password})


def hearts(c, who=""):
    return {(k, key) for k, marks in c.fav.listening_of(who).marks().items() for key, m in marks.items() if m.starred}


def heart(c, album, title, n, on=True):
    assert c.post("/api/yours/star", json={"paths": [rel(album, title, n)], "on": on}).status_code == 200


def sync(c, who=""):
    c.fav.sync(who)
    a = c.fav.account(who)
    assert not a.error, a.error
    return a


def test_the_first_sync_only_adds_then_each_side_follows_the_other(client):
    c, nd = client, client.nd
    heart(c, *SONGS[0])
    heart(c, *SONGS[1])
    nd.star("gav", "s", "s1")
    nd.star("gav", "s", "s3", "2023-02-03T04:05:06Z")
    nd.star("gav", "a", "al-Beta")
    nd.star("gav", "r", "ar-1")
    r = link(c)
    assert r.status_code == 200 and r.json()["on"] and "password" not in r.text and "pw" not in r.text
    sync(c)
    album = next(a.id for a in c.app.state.favourite_sync._here.cat.albums.values() if a.name == "Beta")
    artist = next(iter(c.fav._here.cat.artists))
    everything = {("s", rel(*SONGS[0])), ("s", rel(*SONGS[1])), ("s", rel(*SONGS[3])), ("a", album), ("r", artist)}
    assert hearts(c) == everything
    assert set(nd.stars["gav"]) == {("s", "s0"), ("s", "s1"), ("s", "s3"), ("a", "al-Beta"), ("r", "ar-1")}
    assert c.fav.listening_of("").marks()["s"][rel(*SONGS[3])].starred == pytest.approx(1675397106)  # when it was, not now
    d = c.get("/api/navidrome/sync").json()
    assert d["together"] == 5 and d["result"]["here"] == 3 and d["result"]["there"] == 1 and d["unmatched"] == 0 and not d["running"]
    # Taken away there, then here; and something new on each side at once.
    del nd.stars["gav"]["s", "s0"]
    heart(c, *SONGS[1], on=False)
    heart(c, *SONGS[2])
    nd.star("gav", "s", "s4")
    c.post("/api/yours/favourite", json={"kind": "artist", "name": "Band", "on": False})
    a = sync(c)
    assert hearts(c) == {("s", rel(*SONGS[2])), ("s", rel(*SONGS[3])), ("s", rel(*SONGS[4])), ("a", album)}
    assert set(nd.stars["gav"]) == {("s", "s2"), ("s", "s3"), ("s", "s4"), ("a", "al-Beta")}
    assert {k: a.result[k] for k in ("here", "there", "gone_here", "gone_there")} == {"here": 1, "there": 1, "gone_here": 1, "gone_there": 2}
    # Nothing new: one question, and no change.
    nd.calls.clear()
    sync(c)
    assert nd.calls == ["getStarred2"]


def test_a_song_gone_from_navidrome_keeps_its_heart(client):
    """A rescan that gave it a new ID, or a database started over, isn't you changing your mind."""
    c, nd = client, client.nd
    heart(c, *SONGS[0])
    heart(c, *SONGS[3])
    link(c)
    sync(c)
    nd.songs["new"] = nd.songs.pop("s0") | {"id": "new"}
    nd.stars["gav"].clear()
    nd.songs.pop("s3")
    a = sync(c)
    assert hearts(c) == {("s", rel(*SONGS[0])), ("s", rel(*SONGS[3]))} and set(nd.stars["gav"]) == {("s", "new")}
    assert a.unmatched == ["Rain · Band"]


def test_a_song_moved_or_deleted_in_codetta(client):
    c, nd = client, client.nd
    heart(c, *SONGS[0])
    heart(c, *SONGS[3])
    link(c)
    sync(c)
    c.post("/api/files/rename", json={"path": rel(*SONGS[0]), "name": "renamed.flac"}).raise_for_status()
    c.post("/api/files/delete", json={"paths": [rel(*SONGS[3])]}).raise_for_status()
    wait_for_index(c, len(SONGS) - 1)
    time.sleep(0.5)
    sync(c)
    assert set(nd.stars["gav"]) == {("s", "s0"), ("s", "s3")}  # neither was unfavourited
    assert ("s", "Band/Alpha/renamed.flac") in hearts(c)


def test_many_at_once_asks_first(client, monkeypatch):
    c, nd = client, client.nd
    monkeypatch.setattr(favsync, "HOLD_FROM", 2)
    for s in SONGS[:4]:
        heart(c, *s)
    link(c)
    sync(c)
    nd.stars["gav"].clear()
    a = sync(c)
    assert a.held == {"side": "here", "count": 4} and len(hearts(c)) == 4
    sync(c)  # held: nothing happens until there's an answer
    assert c.post("/api/navidrome/sync/answer", json={"remove": False}).status_code == 200
    sync(c)
    assert len(hearts(c)) == 4 and len(nd.stars["gav"]) == 4
    for s in SONGS[:4]:
        heart(c, *s, on=False)
    assert sync(c).held == {"side": "there", "count": 4} and len(nd.stars["gav"]) == 4
    c.post("/api/navidrome/sync/answer", json={"remove": True})
    a = sync(c)
    assert not nd.stars["gav"] and not a.allow_removals and c.post("/api/navidrome/sync/answer", json={"remove": True}).status_code == 409


def test_a_server_that_fails_halfway_loses_nothing(client):
    c, nd = client, client.nd
    for s in SONGS[:3]:
        heart(c, *s)
    link(c)
    real, n = Navidrome.__call__, [0]

    def flaky(self, method, url, headers, body):
        if "/star?" in url:
            n[0] += 1
            if n[0] == 2:
                raise ServerError("Couldn't reach the server: reset")
        return real(self, method, url, headers, body)
    c.fav.request = lambda *a: flaky(nd, *a)
    c.fav.sync("")
    a = c.fav.account("")
    assert "reset" in a.error and len(a.base) == 1 and len(hearts(c)) == 3  # what was done is remembered
    c.fav.request = nd
    sync(c)
    assert len(nd.stars["gav"]) == 3 and len(hearts(c)) == 3
    nd.down = True
    c.fav.sync("")
    assert a.error and len(hearts(c)) == 3


def test_everyone_has_their_own_and_the_address_is_the_owners(client):
    c, nd = client, client.nd
    c.post("/api/people", json={"username": "sam", "password": "correct horse 2"})
    sam = TestClient(c.app)
    sam.post("/api/auth/login", json={"username": "sam", "password": "correct horse 2"})
    assert link(sam, "sam", "pw2", url="").status_code == 422  # no address yet
    link(c)
    assert link(sam, "sam", "pw2", url="http://169.254.169.254").status_code == 403
    assert link(sam, "sam", "wrong", url="").status_code == 422 and not sam.get("/api/navidrome/sync").json()["on"]
    d = link(sam, "sam", "pw2", url="").json()
    assert d["on"] and "url" not in d  # where it is isn't theirs to know
    nd.star("sam", "s", "s2")
    pid = c.get("/api/people").json()["people"][0]["id"]
    sync(c)
    sync(c, pid)
    assert hearts(c, pid) == {("s", rel(*SONGS[2]))} and not hearts(c) and not nd.stars["gav"]
    file = c.config / "people" / pid / "navidrome-sync.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and stat.S_IMODE((c.config / "navidrome-sync.json").stat().st_mode) == 0o600
    c.delete(f"/api/people/{pid}")
    c.fav.sync("")
    assert not file.exists()


def test_linking_again_and_stopping(client):
    c, nd = client, client.nd
    heart(c, *SONGS[0])
    assert link(c, password="wrong").status_code == 422 and link(c, url="").status_code == 422
    link(c)
    sync(c)
    assert link(c, password="").status_code == 200 and len(c.fav.account("").base) == 1  # the saved password, the same account
    assert link(c, "sam", "").status_code == 422  # another account needs its own
    link(c, "sam", "pw2")
    assert not c.fav.account("").base  # and starts from nothing: it only adds
    sync(c)
    assert ("s", "s0") in nd.stars["sam"] and ("s", "s0") in nd.stars["gav"] and len(hearts(c)) == 1
    # It's remembered over a restart.
    again = favsync.Account(c.config / "navidrome-sync.json")
    assert (again.url, again.username, len(again.base)) == (URL, "sam", 1)
    c.delete("/api/navidrome/sync")
    assert not (c.config / "navidrome-sync.json").exists() and len(hearts(c)) == 1 and ("s", "s0") in nd.stars["sam"]
    assert not c.get("/api/navidrome/sync").json()["on"]


def test_no_sync_while_the_library_is_being_read(client, monkeypatch):
    c, nd = client, client.nd
    heart(c, *SONGS[0])
    link(c)
    monkeypatch.setattr(c.fav, "catalog", lambda: None)
    c.fav.sync("")
    assert not nd.stars["gav"] and c.fav.account("").wanted


def test_a_change_goes_over_soon(client):
    c = client
    link(c)
    sync(c)
    a = c.fav.account("")
    assert not c.fav._due("")
    heart(c, *SONGS[0])
    assert not c.fav._due("")  # a moment, for the rest of an album being hearted
    a.tried -= favsync.SOON
    assert c.fav._due("")
    sync(c)
    a.tried -= favsync.SOON
    assert not c.fav._due("")
    a.tried -= favsync.EVERY
    assert c.fav._due("")


@pytest.fixture
def real_server():
    """Navidrome behind real HTTP, as Codetta meets it (the tests above answer in memory)."""
    import http.server
    import threading
    nd = Navidrome()
    nd.short = 0  # leave this many bytes off the end of each answer

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = nd("GET", URL + self.path, {}, None)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[:len(body) - nd.short])

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield nd, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_thousands_of_favourites_are_read_whole(real_server):
    """#50: 2,713 favourites made a 5.9 MB answer, and Codetta stopped reading at 5 MB."""
    from codetta.core.mediaserver import SubsonicClient, http_request
    nd, url = real_server
    for i in range(3000):
        nd.songs[f"x{i}"] = {"id": f"x{i}", "title": f"Song {i}", "artist": "Band", "album": "Long", "albumId": "al-Long", "comment": "x" * 2100}
        nd.star("gav", "s", f"x{i}")
    there = favsync.There(SubsonicClient(url, "gav", "pw", http_request), None)
    starred = there.starred()
    assert len(starred) == 3000 and ("s", "x2999") in starred


def test_an_answer_that_is_cut_off_says_so(real_server, monkeypatch):
    from codetta.core import mediaserver
    nd, url = real_server
    client = mediaserver.SubsonicClient(url, "gav", "pw", mediaserver.http_request)
    nd.short = 5
    with pytest.raises(ServerError, match="broke off"):
        client.call("ping")
    nd.short = 0
    monkeypatch.setattr(mediaserver, "ANSWER_LIMIT", 20)
    with pytest.raises(ServerError, match="more than Codetta reads"):
        client.call("ping")
