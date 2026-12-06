"""Mixes: each one from made-up listening (core/mixes.py), then through Your music and music apps."""

from datetime import UTC, datetime

from codetta.core.mixes import DAY, Mark, SongInfo, build, week_key

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC).timestamp()  # a Wednesday afternoon


def library(n_albums=12, per=8):
    songs = []
    for a in range(n_albums):
        genre = ["Hip hop", "Jazz", "Rock", "Soul"][a % 4]
        for t in range(per):
            songs.append(SongInfo(f"Artist {a % 6}/Album {a}/{t:02}.flac", f"Artist {a % 6}", f"r{a % 6}", f"a{a}",
                                  [genre], 1970 + 10 * (a % 5), added=NOW - (n_albums - a) * DAY))
    return songs


def ids(mixes):
    return [m.id for m in mixes]


def test_a_new_library_gets_only_what_it_can_honestly_make():
    mixes = build(library(), {}, [], NOW)
    # Nothing played yet: no time-of-day, On Repeat, Rediscover, Essentials or Forgotten Gems mixes.
    assert ids(mixes)[0] == "new"
    assert {"genre-1", "artist-1", "decade-1"} <= set(ids(mixes))
    new = mixes[0]
    assert new.paths[0].startswith("Artist 5/Album 11/")  # the newest album first


def test_time_of_day_mixes_say_they_are_still_learning():
    songs = library()
    marks = {s.path: Mark(plays=10 - i % 10, last_played=NOW - DAY) for i, s in enumerate(songs[:40])}
    history = [(songs[i].path, NOW - DAY * (i % 20)) for i in range(40)]  # 40 plays: not enough yet
    mixes = {m.id: m for m in build(songs, marks, history, NOW)}
    assert {"morning", "afternoon", "evening", "night"} <= set(mixes)
    assert "Still learning" in mixes["morning"].description
    assert set(mixes["morning"].paths).isdisjoint(mixes["evening"].paths)  # four different slices


def test_time_of_day_mixes_use_the_hour_in_your_timezone():
    songs = library()
    morning_song, night_song = songs[0].path, songs[20].path
    history = []
    for d in range(1, 101):  # every day: one song at 08:00 local time, another at 23:00 (UTC-5 here)
        base = datetime(2026, 8, 1, tzinfo=UTC).timestamp() + d * DAY
        history += [(morning_song, base + 13 * 3600), (night_song, base + 4 * 3600 + DAY)]
    history.sort(key=lambda x: x[1])
    mixes = {m.id: m for m in build(songs, {}, history, NOW, offset_minutes=-300)}
    assert mixes["morning"].paths[0] == morning_song and "what you actually play in the morning" in mixes["morning"].description
    assert mixes["night"].paths[0] == night_song


def test_on_repeat_rediscover_essentials_and_gems():
    songs = library()
    p = [s.path for s in songs]
    marks = {p[0]: Mark(plays=40, last_played=NOW - 200 * DAY, starred=1.0),  # loved, long forgotten
             p[1]: Mark(plays=30, last_played=NOW - DAY),
             p[9]: Mark(plays=2, last_played=NOW - 100 * DAY),  # played twice, then forgotten
             p[17]: Mark(plays=5, last_played=NOW - 2 * DAY)}
    history = [(p[1], NOW - 20 * DAY), (p[1], NOW - 3 * DAY), (p[17], NOW - 2 * DAY)]
    mixes = {m.id: m for m in build(songs, marks, history, NOW)}
    assert mixes["onrepeat"].paths == [p[1]]  # twice in 30 days; p[17] only once
    assert mixes["rediscover"].paths == [p[0]]
    assert mixes["essentials"].paths[:2] == [p[0], p[1]]
    assert mixes["gems"].paths == [p[9]]


def test_names_never_change_and_subjects_rotate_weekly():
    songs = library(n_albums=40)
    marks = {s.path: Mark(plays=i % 7) for i, s in enumerate(songs)}
    week1 = {m.id: m for m in build(songs, marks, [], NOW)}
    week2 = {m.id: m for m in build(songs, marks, [], NOW + 7 * DAY)}
    assert [week1[f"artist-{i}"].name for i in (1, 2, 3)] == ["Artist Mix 1", "Artist Mix 2", "Artist Mix 3"]
    assert week_key(NOW + 7 * DAY) == week_key(NOW) + 1
    assert {week1[f"artist-{i}"].subject for i in (1, 2, 3)} != {week2[f"artist-{i}"].subject for i in (1, 2, 3)}
    # The same day gives the same mix, however often it's asked for.
    again = {m.id: m for m in build(songs, marks, [], NOW + 3600)}
    assert again["genre-1"].paths == week1["genre-1"].paths


def test_no_album_takes_over_and_families_can_be_switched_off():
    songs = library(n_albums=3, per=30)  # three big albums of the same genre
    for s in songs:
        s.genres = ["Jazz"]
    songs[0].genres = ["Polka"]  # one song of its own: too little for a mix of its own
    mixes = {m.id: m for m in build(songs, {}, [], NOW)}
    assert len(mixes["genre-1"].paths) == 9  # three from each album
    assert [m.subject for m in mixes.values() if m.family == "genre"] == ["Jazz"]
    assert not any(m.family in ("genre", "new") for m in build(songs, {}, [], NOW, off={"genre", "new"}))


# ---- Through Codetta and music apps -------------------------------------------------------------------

from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: E402, F401 (fixture)
from tests.test_subsonic import client, j, turn_on  # noqa: E402, F401 (fixture)


def test_mixes_in_your_music_and_their_settings(client):  # noqa: F811
    over = client.get("/api/yours").json()
    new = next(m for m in over["mixes"] if m["id"] == "new")
    assert new["name"] == "New in Your Library" and new["count"] == 3
    d = client.get("/api/yours", params={"view": "mix", "album": "new"}).json()
    assert len(d["tracks"]) == 3 and d["description"]
    assert client.get("/api/yours", params={"view": "mix", "album": "nope"}).status_code == 404
    s = client.put("/api/mixes/settings", json={"off": ["new", "made-up"], "tz": -300}).json()
    assert s["off"] == ["new"] and s["tz"] == -300 and "time" in s["families"]
    assert not any(m["id"] == "new" for m in client.get("/api/yours").json()["mixes"])
    client.put("/api/mixes/settings", json={"off": [], "on": False})
    assert client.get("/api/yours").json()["mixes"] == []


def test_mixes_are_read_only_playlists_in_music_apps(client):  # noqa: F811
    pw = turn_on(client)
    lists = j(client, "getPlaylists", pw)["playlists"]["playlist"]
    mix = next(p for p in lists if p["id"] == "mix-new")
    assert mix["readonly"] is True and mix["name"] == "New in Your Library" and mix["songCount"] == 3
    assert len(j(client, "getPlaylist", pw, id="mix-new")["playlist"]["entry"]) == 3
    for method, extra in (("deletePlaylist", {"id": "mix-new"}), ("updatePlaylist", {"playlistId": "mix-new", "name": "Mine"}),
                          ("createPlaylist", {"playlistId": "mix-new", "name": "Mine"})):
        assert j(client, method, pw, **extra)["error"]["code"] == 50, method
    client.put("/api/mixes/settings", json={"apps": False})  # Codetta only
    assert not any(p["id"].startswith("mix-") for p in j(client, "getPlaylists", pw)["playlists"].get("playlist", []))
    assert j(client, "getPlaylist", pw, id="mix-new")["error"]["code"] == 70
    assert any(m["id"] == "new" for m in client.get("/api/yours").json()["mixes"])  # still in Your music
