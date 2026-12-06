"""Recently added means added: when a file arrived, kept apart from its modification time, which every
tag save changes (Codetta writes a fresh copy and swaps it in). Recently updated is the old order."""

import os
import shutil
import time

from fastapi.testclient import TestClient

from codetta.core.added import AddedDates
from codetta.core.engine import MetadataEngine
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

LONG_AGO = 1_500_000_000  # 2017


def test_first_scan_dates_by_modification_time_then_new_files_by_now(tmp_path):
    d = AddedDates(tmp_path / "added.sqlite3")
    d.note([("A/1.flac", LONG_AGO)])
    assert d.all()["A/1.flac"] == LONG_AGO  # an existing library looks the same on day one
    d.mark_seeded()
    before = time.time()
    d.note([("A/2.flac", LONG_AGO), ("A/1.flac", time.time())])  # copied in with an old date; A/1 re-saved
    dates = d.all()
    assert dates["A/2.flac"] >= before  # new to the library now, whatever its file date says
    assert dates["A/1.flac"] == LONG_AGO  # a known file keeps its date
    # The store survives a restart, still seeded.
    again = AddedDates(tmp_path / "added.sqlite3")
    assert again.seeded and again.all() == dates


def test_a_move_carries_the_date_even_if_the_new_path_was_seen_first(tmp_path):
    d = AddedDates(tmp_path / "added.sqlite3")
    d.note([("A/1.flac", LONG_AGO)])
    d.mark_seeded()
    d.note([("B/1.flac", 0)])  # the index saw the new path before the activity log said it was a move
    d.move([("A/1.flac", "B/1.flac")])
    assert d.all() == {"B/1.flac": LONG_AGO}
    d.forget(["B/1.flac"])
    assert d.all() == {}


def _library(tmp_path, n=3):
    engine = MetadataEngine()
    music = tmp_path / "music"
    (music / "Artist/Album").mkdir(parents=True)
    for i in range(1, n + 1):
        p = music / f"Artist/Album/0{i}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", p)
        engine.update_tags(p, {"title": f"Song {i}", "artist": "Artist", "album": "Album", "albumartist": "Artist",
                               "tracknumber": str(i)})
        os.utime(p, (LONG_AGO + i, LONG_AGO + i))  # 03 is the newest file
    return music


def _wait(c, cond):
    for _ in range(300):
        d = c.get("/api/yours").json()
        if cond(d):
            return d
        time.sleep(0.05)
    raise AssertionError("the library never caught up")


def _titles(songs):
    return [t["tags"]["title"][0] for t in songs]


def test_editing_tags_moves_a_song_to_recently_updated_not_recently_added(tmp_path):
    music = _library(tmp_path)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        d = _wait(c, lambda d: d["songs"] == 3)
        assert _titles(d["recent_songs"]) == ["Song 3", "Song 2", "Song 1"]
        assert c.patch("/api/tracks", json={"paths": ["Artist/Album/01.flac"], "changes": {"genre": "Jazz"}}).status_code == 200
        d = _wait(c, lambda d: _titles(d["updated_songs"])[0] == "Song 1")
        assert _titles(d["recent_songs"]) == ["Song 3", "Song 2", "Song 1"]  # a tag edit isn't "added"
        assert d["recent_albums"][0]["added"] == LONG_AGO + 3
        assert d["updated_albums"][0]["updated"] > LONG_AGO + 3


def test_a_new_file_is_recently_added_even_with_an_old_date_and_a_move_keeps_its_date(tmp_path):
    music = _library(tmp_path)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        _wait(c, lambda d: d["songs"] == 3)
        index = c.app.state.index
        for _ in range(100):  # the first full scan has to finish before new files count as new
            if index.added.seeded:
                break
            time.sleep(0.05)
        assert index.added.seeded
        new = music / "Artist/Album/04.flac"
        shutil.copy2(music / "Artist/Album/01.flac", new)
        MetadataEngine().update_tags(new, {"title": "Song 4", "tracknumber": "4"})
        os.utime(new, (LONG_AGO - 1000, LONG_AGO - 1000))  # copied in keeping a very old file date
        index.request_rescan(force=True)  # music added outside Codetta: the next full scan finds it
        d = _wait(c, lambda d: d["songs"] == 4)
        assert _titles(d["recent_songs"])[0] == "Song 4"
        # Codetta moves the oldest song: it keeps its place.
        (music / "Elsewhere").mkdir()
        assert c.post("/api/files/move", json={"paths": ["Artist/Album/01.flac"], "to": "Elsewhere"}).status_code == 200
        d = _wait(c, lambda d: any(t["path"].startswith("Elsewhere/") for t in d["recent_songs"]))
        assert _titles(d["recent_songs"]) == ["Song 4", "Song 3", "Song 2", "Song 1"]


def test_upgrading_an_existing_index_dates_files_by_modification_time(tmp_path):
    music = _library(tmp_path)
    config = tmp_path / "config"
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        _wait(c, lambda d: d["songs"] == 3)
    (config / "library-added.sqlite3").unlink()  # as if the index came from a version before this one
    with TestClient(create_app(Settings(music_dir=music, config_dir=config, auth=False))) as c:
        d = _wait(c, lambda d: d["songs"] == 3 and d["recent_albums"] and d["recent_albums"][0]["added"] == LONG_AGO + 3)
        assert _titles(d["recent_songs"]) == ["Song 3", "Song 2", "Song 1"]


def test_music_apps_get_the_added_date_as_created():
    from codetta.core.subsonic import Catalog
    tags = {"title": ["T"], "artist": ["A"], "album": ["Al"], "albumartist": ["A"]}
    cat = Catalog([("A/Al/1.flac", 1, 1_800_000_000 * 10**9, {"tags": tags})], {"A/Al/1.flac": LONG_AGO})
    song = next(iter(cat.songs.values()))
    album = next(iter(cat.albums.values()))
    assert (song.added, album.created, album.updated) == (LONG_AGO, LONG_AGO, 1_800_000_000)
    assert Catalog([("A/Al/1.flac", 1, 1_800_000_000 * 10**9, {"tags": tags})]).albums[album.id].created == 1_800_000_000  # no date kept: file time


def test_songs_keep_their_artist_next_to_the_added_date():
    """The added date went into the song record by position once, pushing out its artist ID (never released)."""
    from codetta.core.subsonic import Catalog, artist_id
    tags = {"title": ["T"], "artist": ["Guest"], "album": ["Al"], "albumartist": ["Band"]}
    song = next(iter(Catalog([("A/Al/1.flac", 1, 2 * 10**9, {"tags": tags})], {"A/Al/1.flac": LONG_AGO}).songs.values()))
    assert song.artist_id == artist_id("Band") and song.added == LONG_AGO and song.mtime == 2
