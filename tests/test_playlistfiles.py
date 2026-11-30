"""Playlists as .m3u8 files (kept up to date, only Codetta's own files touched), playlist files
imported from the library, and Spotify exports matched by artist and title."""

import shutil
import time

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.playlistfiles import (
    MARK,
    SongMatcher,
    file_name,
    m3u8_text,
    parse,
    resolve_entries,
    title_key,
)
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

SONGS = {
    "Fleetwood Mac/Rumours/01 Second Hand News.flac": ("Second Hand News", "Fleetwood Mac", "Rumours"),
    "Fleetwood Mac/Rumours/02 Dreams.flac": ("Dreams", "Fleetwood Mac", "Rumours"),
    "Fleetwood Mac/Greatest Hits/05 Dreams.flac": ("Dreams", "Fleetwood Mac", "Greatest Hits"),
    "Frank Ocean/Blond/01 Nikes.flac": ("Nikes", "Frank Ocean", "Blond"),
    "Kehlani/Sweet/01 Sweet.flac": ("Sweet (feat. Zayn)", "Kehlani; Zayn", "Sweet"),
}


# --- Unit -----------------------------------------------------------------------------------


def test_m3u8_is_relative_to_its_folder():
    text = m3u8_text("Road trip", ["Frank Ocean/Blond/01 Nikes.flac", "Kehlani/Sweet/01 Sweet.flac"], "Playlists",
                     lambda p: (314, "Frank Ocean - Nikes") if "Nikes" in p else None)
    lines = text.splitlines()
    assert lines[0] == "#EXTM3U" and lines[1].startswith(MARK) and "#PLAYLIST:Road trip" in lines
    assert "#EXTINF:314,Frank Ocean - Nikes" in lines
    assert "../Frank Ocean/Blond/01 Nikes.flac" in lines and "../Kehlani/Sweet/01 Sweet.flac" in lines
    assert "Frank Ocean/Blond/01 Nikes.flac" in m3u8_text("x", ["Frank Ocean/Blond/01 Nikes.flac"], "").splitlines()


def test_file_names_are_safe_and_distinct():
    taken = {"mix.m3u8"}
    assert file_name("Mix", taken) == "Mix (2).m3u8"
    assert file_name("AC/DC: best?", taken) == "AC DC best.m3u8"
    assert file_name("...", taken) == "Playlist.m3u8"


def test_entries_of_every_kind_find_their_song():
    lib = {"Frank Ocean/Blond/01 Nikes.flac", "Kehlani/Sweet/01 Sweet.flac", "Mixes/song.mp3"}
    tails = {"blond/01 nikes.flac": "Frank Ocean/Blond/01 Nikes.flac"}
    name, entries = parse("#EXTM3U\n#PLAYLIST:Old\n#EXTINF:1,x\n../Kehlani/Sweet/01 Sweet.flac\nsong.mp3\n"
                          "/mnt/nas/music/Frank Ocean/Blond/01 Nikes.flac\n"
                          "file:///C:/Users/me/Music/Frank%20Ocean/Blond/01%20Nikes.flac\n"
                          "C:\\Music\\Frank Ocean\\Blond\\01 Nikes.flac\nhttp://radio.example/stream\nGone/missing.flac\n")
    assert name == "Old"
    found, missing = resolve_entries(entries, "Mixes/old.m3u", lib.__contains__,
                                     lambda tail: tails.get(tail.casefold()) or next((p for p in lib if p.casefold().endswith(tail.casefold())), None))
    assert found == ["Kehlani/Sweet/01 Sweet.flac", "Mixes/song.mp3"] + ["Frank Ocean/Blond/01 Nikes.flac"] * 3
    assert missing == ["http://radio.example/stream", "Gone/missing.flac"]
    found, _ = resolve_entries(["../../../etc/passwd"], "Mixes/old.m3u", lambda p: True)
    assert found == []  # never outside the library


def test_songs_match_by_artist_and_title():
    m = SongMatcher((p, {"tags": {"title": [t], "artist": [a], "album": [al]}}) for p, (t, a, al) in SONGS.items())
    assert title_key("Dreams - 2004 Remaster") == "dreams" and title_key("Sweet (feat. Zayn)") == "sweet"
    assert m.find("Dreams - 2004 Remaster", "Fleetwood Mac", "Rumours (Super Deluxe)") in (
        "Fleetwood Mac/Rumours/02 Dreams.flac", "Fleetwood Mac/Greatest Hits/05 Dreams.flac")
    assert m.find("Dreams", "Fleetwood Mac", "Greatest Hits") == "Fleetwood Mac/Greatest Hits/05 Dreams.flac"
    assert m.find("Sweet", "Kehlani, Zayn") == "Kehlani/Sweet/01 Sweet.flac"
    assert m.find("Dreams", "The Cranberries") is None
    assert m.find("Ivy", "Frank Ocean") is None


# --- Through the API ------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    music = tmp_path / "music"
    engine = MetadataEngine()
    for rel, (title, artist, album) in SONGS.items():
        (music / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES_DIR / "sample.flac", music / rel)
        engine.update_tags(music / rel, {"title": title, "artist": artist, "album": album})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        end = time.time() + 10
        while c.get("/api/library-health/summary").json()["indexing"]:
            assert time.time() < end
            time.sleep(0.05)
        c.music = music
        yield c


def playlists(c):
    return {p["name"]: p for p in c.get("/api/yours").json()["playlists"]}


def test_playlists_are_saved_as_files_and_kept_up_to_date(client):
    c, music = client, client.music
    (music / "Playlists").mkdir()
    (music / "Playlists" / "Mine.m3u").write_text("Frank Ocean/Blond/01 Nikes.flac\n")  # someone else's file
    pid = c.post("/api/playlists", json={"name": "Road trip", "paths": ["Frank Ocean/Blond/01 Nikes.flac"]}).json()["id"]
    assert c.get("/api/playlist-files/settings").json() == {"folder": None, "on": False, "files": 0}
    assert not (music / "Playlists" / "Road trip.m3u8").exists()  # off until a folder is chosen

    res = c.put("/api/playlist-files/settings", json={"folder": "Playlists"}).json()
    assert res["on"] and res["written"] == 1
    text = (music / "Playlists" / "Road trip.m3u8").read_text()
    assert "../Frank Ocean/Blond/01 Nikes.flac" in text and MARK in text

    c.put(f"/api/playlists/{pid}", json={"name": "Long drive", "add": ["Kehlani/Sweet/01 Sweet.flac"]})
    end = time.time() + 10
    while not (music / "Playlists" / "Long drive.m3u8").exists():
        assert time.time() < end
        time.sleep(0.1)
    assert not (music / "Playlists" / "Road trip.m3u8").exists()  # renamed: the old file went
    assert "../Kehlani/Sweet/01 Sweet.flac" in (music / "Playlists" / "Long drive.m3u8").read_text()

    c.put("/api/playlist-files/settings", json={"folder": None})
    assert not (music / "Playlists" / "Long drive.m3u8").exists()
    assert (music / "Playlists" / "Mine.m3u").exists()  # never touched: Codetta didn't write it

    for bad in ("../outside", "@inbox", "Frank Ocean/Blond/01 Nikes.flac"):
        assert c.put("/api/playlist-files/settings", json={"folder": bad}).status_code == 422


def test_playlist_files_in_the_library_import_once(client):
    c, music = client, client.music
    (music / "Old").mkdir()
    (music / "Old" / "Party.m3u8").write_text("#EXTM3U\n#PLAYLIST:Party mix\n../Frank Ocean/Blond/01 Nikes.flac\n"
                                             "/media/other/Kehlani/Sweet/01 Sweet.flac\n../Nope/gone.flac\n")
    (music / "Old" / "Ours.m3u8").write_text(f"#EXTM3U\n{MARK} wrote this\nFrank Ocean/Blond/01 Nikes.flac\n")
    found = c.get("/api/playlist-files").json()["files"]
    assert [(f["path"], f["name"], f["entries"], f["found"], f["imported"]) for f in found] == [
        ("Old/Party.m3u8", "Party mix", 3, 2, None)]  # Codetta's own files aren't offered

    made = c.post("/api/playlist-files/import", json={"paths": ["Old/Party.m3u8"]}).json()["playlists"]
    assert made[0]["songs"] == 2 and made[0]["missing"] == 1
    assert playlists(c)["Party mix"]["tracks"] == 2
    c.post("/api/playlist-files/import", json={"paths": ["Old/Party.m3u8"]})
    assert len(playlists(c)) == 1  # imported again: updated, not doubled
    assert c.get("/api/playlist-files").json()["files"][0]["imported"] == made[0]["id"]


def test_spotify_export_is_matched_by_name(client):
    c = client
    body = {"preview": True, "playlists": [
        {"name": "Summer", "tracks": [{"title": "Dreams - 2004 Remaster", "artist": "Fleetwood Mac", "album": "Rumours"},
                                      {"title": "Nikes", "artist": "Frank Ocean", "album": "Blonde"},
                                      {"title": "Linger", "artist": "The Cranberries", "album": "Everybody Else"}]},
        {"name": "Nothing here", "tracks": [{"title": "Zombie", "artist": "The Cranberries"}]}]}
    preview = c.post("/api/playlists/spotify", json=body).json()["playlists"]
    assert [(p["name"], p["found"], p["songs"]) for p in preview] == [("Summer", 2, 3), ("Nothing here", 0, 1)]
    assert preview[0]["missing"] == [{"title": "Linger", "artist": "The Cranberries", "album": "Everybody Else"}]
    assert playlists(c) == {}  # a preview makes nothing

    c.post("/api/playlists", json={"name": "Summer", "paths": []})
    made = c.post("/api/playlists/spotify", json={**body, "preview": False}).json()["playlists"]
    assert made[0]["name"] == "Summer (Spotify)" and "id" not in made[1]  # no songs found: no empty playlist
    pl = c.get("/api/yours", params={"view": "playlist", "id": made[0]["id"]}).json()
    assert [t["path"] for t in pl["tracks"]] == ["Fleetwood Mac/Rumours/02 Dreams.flac", "Frank Ocean/Blond/01 Nikes.flac"]


def test_playlist_names_cant_leave_their_folder(client, tmp_path):
    c, music = client, client.music
    for name in ("../../escape", "/etc/passwd", "..", "a\\..\\..\\b", "con:x"):
        c.post("/api/playlists", json={"name": name, "paths": ["Frank Ocean/Blond/01 Nikes.flac"]})
    c.put("/api/playlist-files/settings", json={"folder": "Playlists"})
    written = sorted(p.name for p in (music / "Playlists").iterdir())
    assert len(written) == 5 and all(n.endswith(".m3u8") and "/" not in n and "\\" not in n for n in written)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.m3u8")) == [f"music/Playlists/{n}" for n in written]
    assert c.post("/api/playlist-files/import", json={"paths": ["../config/listening.sqlite3"]}).status_code == 422
    assert c.post("/api/playlist-files/import", json={"paths": ["Frank Ocean/Blond/01 Nikes.flac"]}).status_code == 422
