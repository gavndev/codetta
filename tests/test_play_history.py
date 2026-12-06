"""The play history: every play with when and where (the page or a music app), kept per person, following
moved files. It's what mixes like "what you play in the morning" will be built from."""

import sqlite3
import time

from codetta.core.listening import Listening
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)
from tests.test_subsonic import client, first_song_ids, j, turn_on  # noqa: F401 (fixture)


def test_each_play_is_kept_with_when_and_where(tmp_path):
    store = Listening(tmp_path / "listening.sqlite3")
    store.played("A/1.flac", 1000.0, client="Codetta")
    store.played("A/1.flac", 2000.0, client="Symfonium")
    store.played("A/2.flac", 1500.0)
    assert store.play_history() == [("A/1.flac", 1000.0, "Codetta"), ("A/2.flac", 1500.0, ""), ("A/1.flac", 2000.0, "Symfonium")]
    assert store.play_history(since=1200, until=1800) == [("A/2.flac", 1500.0, "")]
    assert store.marks()["s"]["A/1.flac"].plays == 2  # the all-time count is unchanged


def test_a_play_sent_twice_counts_once_in_the_history(tmp_path):
    store = Listening(tmp_path / "listening.sqlite3")
    for _ in range(2):  # a music app resending its offline plays: same song, same moment
        store.played("A/1.flac", 1000.0, client="Amperfy")
    assert len(store.play_history()) == 1


def test_the_history_follows_a_moved_file(tmp_path):
    store = Listening(tmp_path / "listening.sqlite3")
    store.played("A/1.flac", 1000.0)
    store.played("B/1.flac", 1000.0)  # the same moment under both names (merged, kept once)
    store.played("A/1.flac", 3000.0)
    store.move([("A/1.flac", "B/1.flac")])
    assert store.play_history() == [("B/1.flac", 1000.0, ""), ("B/1.flac", 3000.0, "")]


def test_an_existing_listening_file_gets_the_history_without_losing_anything(tmp_path):
    f = tmp_path / "listening.sqlite3"
    old = sqlite3.connect(f)  # a 0.18.0 file: marks but no plays table
    old.execute("CREATE TABLE marks (kind TEXT NOT NULL, key TEXT NOT NULL, starred REAL, rating INTEGER, "
                "plays INTEGER NOT NULL DEFAULT 0, last_played REAL, fp TEXT NOT NULL DEFAULT '', PRIMARY KEY (kind, key)) WITHOUT ROWID")
    old.execute("INSERT INTO marks (kind, key, starred, plays, last_played) VALUES ('s', 'A/1.flac', 5.0, 7, 900.0)")
    old.commit()
    old.close()
    store = Listening(f)
    assert store.marks()["s"]["A/1.flac"].plays == 7 and store.marks()["s"]["A/1.flac"].starred == 5.0
    store.played("A/1.flac", 1000.0, client="Codetta")
    assert store.play_history() == [("A/1.flac", 1000.0, "Codetta")] and store.marks()["s"]["A/1.flac"].plays == 8


def test_plays_from_the_page_and_music_apps_are_logged(client, tmp_path):  # noqa: F811
    pw = turn_on(client)
    _, _, songs = first_song_ids(client, pw)
    before = time.time() - 1
    j(client, "scrobble", pw, id=songs[0], submission="true", c="Symfonium")
    j(client, "scrobble", pw, id=songs[1], submission="false", c="Symfonium")  # only "now playing": not a play
    path = next(t["path"] for t in client.get("/api/search", params={"q": "opening"}).json()["tracks"])
    assert client.post("/api/played", json={"path": path}).status_code == 200
    db = sqlite3.connect(tmp_path / "config" / "listening.sqlite3")
    rows = db.execute("SELECT client, at FROM plays ORDER BY at").fetchall()
    assert [c for c, _ in rows] == ["Symfonium", "Codetta"] and all(at >= before for _, at in rows)
