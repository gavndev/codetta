"""Moving from Navidrome (core/ndimport.py, routes/navidrome.py): reading a copy of its database (old
and new ways of storing times), finding its songs in the library, bringing in favourites, ratings,
play counts, playlists and plays without overruling what's already in Codetta, and taking exactly
that back out."""

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from codetta.core import ndimport
from codetta.core.listening import Listening
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

ONE, TWO, THREE = (f"Coda Tester/Fixture Album/0{n}.{ext}" for n, ext in ((1, "flac"), (2, "mp3"), (3, "m4a")))
MS = 1_750_000_000_000  # a time in Unix milliseconds, as Navidrome stores them since late 2026


def make_navidrome(path, millis=False):
    """A small navidrome.db: two people, four songs (one moved since, one not in the library)."""
    t = (lambda text, ms: ms) if millis else (lambda text, ms: text)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE user (id TEXT PRIMARY KEY, user_name TEXT, name TEXT);
        CREATE TABLE media_file (id TEXT PRIMARY KEY, path TEXT, title TEXT, artist TEXT, album TEXT, album_id TEXT,
                                 artist_id TEXT, mbz_recording_id TEXT);
        CREATE TABLE artist (id TEXT PRIMARY KEY, name TEXT, mbz_artist_id TEXT);
        CREATE TABLE annotation (user_id TEXT, item_id TEXT, item_type TEXT, play_count INTEGER, play_date, rating INTEGER,
                                 starred BOOL, starred_at, rated_at);
        CREATE TABLE playlist (id TEXT PRIMARY KEY, name TEXT, comment TEXT, owner_id TEXT, public BOOL, rules TEXT);
        CREATE TABLE playlist_tracks (id INTEGER, playlist_id TEXT, media_file_id TEXT);
        CREATE TABLE scrobbles (id INTEGER PRIMARY KEY, media_file_id TEXT, user_id TEXT, submission_time INTEGER);
    """)
    db.executemany("INSERT INTO user VALUES (?, ?, ?)", [("u1", "gav", "Gav"), ("u2", "sam", "Sam")])
    db.executemany("INSERT INTO media_file VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
        ("m1", "Coda Tester/Fixture Album/01.flac", "opening", "Coda Tester", "Fixture Album", "al1", "a1", ""),  # relative
        ("m2", "/music/Coda Tester/Fixture Album/02.mp3", "Middle", "Coda Tester", "Fixture Album", "al1", "a1", ""),  # absolute
        ("m3", "/music/Old Folder/03 Closing.m4a", "Closing", "Coda Tester", "Fixture Album", "al1", "a1", ""),  # moved since
        ("m4", "/music/Gone/x.flac", "Not here", "Nobody", "Nothing", "al9", "a9", ""),
    ])
    db.execute("INSERT INTO artist VALUES ('a1', 'Coda Tester', '')")
    db.executemany("INSERT INTO annotation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        ("u1", "m1", "media_file", 12, t("2026-03-01 10:00:00.123456789+00:00", MS), 5, 1, t("2025-06-01 12:00:00+00:00", MS - 10**9), None),
        ("u1", "m2", "media_file", 3, t("2026-02-01T08:00:00Z", MS), 4, 1, t("2025-01-01 00:00:00", MS), None),
        ("u1", "m4", "media_file", 99, None, 0, 1, None, None),
        ("u1", "al1", "album", 15, None, 0, 1, t("2025-07-01 00:00:00+00:00", MS), None),
        ("u1", "a1", "artist", 0, None, 3, 1, t("0001-01-01 00:00:00+00:00", None), None),  # a "zero" time
        ("u2", "m1", "media_file", 1, None, 0, 0, None, None),
    ])
    db.executemany("INSERT INTO playlist VALUES (?, ?, ?, ?, ?, ?)", [
        ("p1", "Road trip", "For the car", "u1", 0, ""), ("p2", "Smart one", "", "u1", 0, '{"all": []}'),
        ("p3", "Sam's", "", "u2", 0, None)])
    db.executemany("INSERT INTO playlist_tracks VALUES (?, ?, ?)", [(1, "p1", "m2"), (2, "p1", "m1"), (3, "p1", "m4"), (1, "p3", "m1")])
    now = int(time.time())
    db.executemany("INSERT INTO scrobbles (media_file_id, user_id, submission_time) VALUES (?, ?, ?)",
                   [("m1", "u1", now - 5000), ("m1", "u1", now - 3000), ("m4", "u1", now - 100), ("m1", "u2", now - 50)])
    db.commit()
    db.close()
    return path.read_bytes()


@pytest.mark.parametrize(("value", "seconds"), [
    ("2026-03-01 10:00:00.123456789+00:00", 1772359200.123456), ("2026-02-01T08:00:00Z", 1769932800.0),
    ("2025-01-01 00:00:00", 1735689600.0), (MS, MS / 1000), (str(MS), MS / 1000), (1_700_000_000, 1_700_000_000.0),
    ("0001-01-01 00:00:00+00:00", None), ("", None), (None, None), (0, None), ("whenever", None)])
def test_navidrome_times_however_they_were_stored(value, seconds):
    got = ndimport.when(value)
    assert got == pytest.approx(seconds) if seconds else got is None


def test_marks_from_elsewhere_never_overrule_yours_and_come_out_exactly(tmp_path):
    store = Listening(tmp_path / "l.sqlite3")
    store.star("s", ["mine.flac"])
    store.rate("s", "mine.flac", 2)
    store.played("mine.flac", when=2000)
    mine = store.marks()["s"]["mine.flac"]
    out = store.import_marks("Navidrome", [("s", "mine.flac", 10, 5000, 100.0, 5, "fp"),  # yours stay; plays add up
                                           ("s", "new.flac", 0, None, 300.0, 4, ""),
                                           ("a", "al-1", 0, None, None, None, "")])  # nothing to bring in
    assert out == {"favourites": 1, "ratings": 1, "plays": 10}
    m = store.marks()["s"]
    assert (m["mine.flac"].starred, m["mine.flac"].rating, m["mine.flac"].plays, m["mine.flac"].last_played) == (mine.starred, 2, 11, 5000)
    assert (m["new.flac"].starred, m["new.flac"].rating) == (300.0, 4) and "al-1" not in store.marks()["a"]
    assert store.imported("Navidrome") == {"favourites": 1, "ratings": 1, "plays": 10}
    store.move([("new.flac", "moved.flac")])  # it follows the song
    store.played("mine.flac", when=9000)  # played since: that stays
    assert store.remove_import("Navidrome") == {"favourites": 1, "ratings": 1, "plays": 10}
    m = store.marks()["s"]
    assert (m["mine.flac"].starred, m["mine.flac"].rating, m["mine.flac"].plays, m["mine.flac"].last_played) == (mine.starred, 2, 2, 9000)
    assert "moved.flac" not in m and store.imported("Navidrome") == {"favourites": 0, "ratings": 0, "plays": 0}


def test_songs_are_found_by_the_end_of_their_path_then_by_their_tags():
    tracks = [("Rock/A/One.flac", {"tags": {"title": ["One"], "artist": ["A"]}}),
              ("Pop/A/One.flac", {"tags": {"title": ["One"], "artist": ["A"]}}),
              ("B/Two.flac", {"tags": {"title": ["Two"], "artist": ["B"], "musicbrainz_trackid": ["mb-2"]}})]
    find = ndimport.SongFinder(tracks).find
    assert find(ndimport.NdSong("1", "/data/music/Rock/A/One.flac")) == "Rock/A/One.flac"
    assert find(ndimport.NdSong("2", "C:\\Music\\Pop\\A\\One.flac")) == "Pop/A/One.flac"
    assert find(ndimport.NdSong("3", "/music/Elsewhere/Two (1).flac", "Two", "B")) == "B/Two.flac"  # renamed: by tags
    assert find(ndimport.NdSong("4", "/x/renamed.flac", "Wrong", "Nobody", mbid="MB-2")) == "B/Two.flac"  # by MusicBrainz ID
    assert find(ndimport.NdSong("5", "/x/One.flac", "Nothing", "Nobody")) is None  # two with that name and no folder to tell


def test_a_file_that_isnt_navidromes_is_turned_away(tmp_path):
    other = tmp_path / "other.db"
    sqlite3.connect(other).executescript("CREATE TABLE notes (x); CREATE VIEW user AS SELECT 1 AS id;"
                                         "CREATE TABLE media_file (id); CREATE TABLE annotation (id);")
    with pytest.raises(ndimport.NavidromeError, match="isn't a Navidrome database"):
        ndimport.NavidromeDB(other)  # a view standing in for a table doesn't count
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database at all" * 100)
    with pytest.raises(ndimport.NavidromeError):
        ndimport.NavidromeDB(junk)


@pytest.fixture
def client(album_dir, tmp_path):  # noqa: F811
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            if len(c.get("/api/search", params={"q": "Coda Tester"}).json().get("tracks") or []) == 3:
                break
            time.sleep(0.05)
        yield c


@pytest.mark.parametrize("millis", [False, True])
def test_moving_from_navidrome(client, tmp_path, millis):
    c = client
    c.post("/api/yours/star", json={"paths": [TWO]})  # already a favourite here: it keeps its own date
    assert c.get("/api/navidrome").json() == {"imported": {"favourites": 0, "ratings": 0, "plays": 0, "history": 0, "playlists": 0, "smart": 0},
                                              "pending": None}
    assert c.post("/api/navidrome/import", json={"user": "u1"}).status_code == 409  # nothing uploaded
    up = c.put("/api/navidrome/db", content=make_navidrome(tmp_path / "navidrome.db", millis)).json()
    assert [(u["name"], u["favourites"], u["ratings"], u["plays"], u["playlists"]) for u in up["pending"]["users"]] == [
        ("gav", 5, 3, 129, 2), ("sam", 0, 0, 1, 1)]
    assert c.get("/api/navidrome").json()["pending"]["users"][0]["id"] == "u1"  # still there when Settings opens again
    assert c.post("/api/navidrome/import", json={"user": "nobody"}).status_code == 422

    r = c.post("/api/navidrome/import", json={"user": "u1"}).json()
    assert r["result"] == {"favourites": 3, "ratings": 3, "plays": 30, "history": 2, "playlists": 1, "smart": 1, "found": 3, "total": 4}
    assert r["pending"] is None  # the uploaded copy is gone
    assert r["imported"] == {"favourites": 3, "ratings": 3, "plays": 30, "history": 2, "playlists": 1, "smart": 1}
    yours = c.get("/api/yours").json()
    assert yours["starred"] == 2 and yours["starred_albums"] == 1 and yours["starred_artists"] == 1
    road = next(p for p in yours["playlists"] if p["name"] == "Road trip")
    assert road["tracks"] == 2 and road["first"] == TWO  # in Navidrome's order, without the song that isn't here
    assert not any(p["name"] == "Smart one" for p in yours["playlists"])  # not a fixed list of songs: a smart playlist
    smart = c.get("/api/smart-playlists").json()["playlists"]
    assert [(p["name"], p["from"], p["count"]) for p in smart] == [("Smart one", "navidrome", 3)]  # its rules, worked out here
    assert c.get("/api/stats", params={"period": "week"}).json()["totals"]["plays"] == 2

    # Bringing it in again replaces the last import rather than adding it twice.
    c.put("/api/navidrome/db", content=(tmp_path / "navidrome.db").read_bytes())
    again = c.post("/api/navidrome/import", json={"user": "u1"}).json()
    assert again["imported"]["plays"] == 30 and sum(p["name"].startswith("Road trip") for p in c.get("/api/yours").json()["playlists"]) == 1

    gone = c.delete("/api/navidrome").json()
    assert gone["removed"]["plays"] == 30 and gone["removed"]["playlists"] == 1 and gone["removed"]["history"] == 2
    assert gone["removed"]["smart"] == 1 and c.get("/api/smart-playlists").json()["playlists"] == []
    yours = c.get("/api/yours").json()
    assert yours["starred"] == 1 and yours["starred_albums"] == 0 and yours["playlists"] == []  # your own favourite stays
    assert c.get("/api/stats", params={"period": "week"}).json()["totals"]["plays"] == 0


def test_an_upload_that_isnt_navidromes_is_refused_and_not_kept(client, tmp_path):
    r = client.put("/api/navidrome/db", content=b"SQLite format 3\x00" + b"\x00" * 2000)
    assert r.status_code == 422 and "Navidrome" in r.json()["detail"]
    assert client.get("/api/navidrome").json()["pending"] is None
    assert not list((tmp_path / "config" / "navidrome-upload").glob("*.db"))
