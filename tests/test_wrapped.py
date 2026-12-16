"""Codetta Wrapped: a listener's year in music (core/wrapped.py), and through the page's API
(routes/stats.py): when it's open, what each card counts, and that each person sees only their own."""

import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from codetta.core import wrapped
from codetta.core.lbimport import CLIENT as IMPORTED
from codetta.core.listening import Listening
from codetta.core.stats import SongInfo
from codetta.web.app import Settings, create_app
from codetta.web.routes import stats as stats_routes
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp()
SONGS = {
    "a/1.flac": SongInfo("One", ("Ann",), "First", "al-1", "Ann", ("Jazz", "Soul"), 180.0, "a/1.flac", "h1"),
    "a/2.flac": SongInfo("Two", ("Ann", "Bob"), "First", "al-1", "Ann", ("jazz",), 240.0, "a/1.flac", "h1"),
    "b/1.flac": SongInfo("Three", ("Bob",), "Second", "al-2", "Bob", ("Hip Hop",), 120.0),
    "c/1.flac": SongInfo("Four", ("Cleo",), "Third", "al-3", "Cleo", ("Hip-Hop",), 200.0),
}


def at(month, day, hour=12, minute=0, year=2026):
    return datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp()


def filler(n=30, path="a/1.flac", month=3, year=2026):
    """Enough plays (one a day) for a year to have a story."""
    return [(path, at(month, 1, 12, year=year) + i * 86400, "") for i in range(n)]


def test_it_opens_in_december_and_january():
    assert wrapped.season(at(12, 1, 0, 30)) == 2026
    assert wrapped.season(at(1, 31, 12, year=2027)) == 2026  # January: the year that just ended
    assert wrapped.season(at(2, 1, 12, year=2027)) is None
    assert wrapped.season(at(11, 30, 12)) is None
    # Your own clock: 1 am on Dec 1 in UTC is still November 30 in Chicago.
    assert wrapped.season(at(12, 1, 1), "America/Chicago") is None
    assert wrapped.open_until(2026).isoformat() == "2027-01-31"
    assert 2026 in wrapped.PREVIEW_YEARS


def test_too_little_listening_has_no_wrapped():
    assert wrapped.build(filler(wrapped.MIN_PLAYS - 1), SONGS, 2026, NOW) is None
    assert wrapped.build(filler(wrapped.MIN_PLAYS), SONGS, 2026, NOW) is not None


def test_tops_totals_and_where_the_plays_came_from():
    history = filler(30) + [("a/2.flac", at(5, 2), IMPORTED), ("b/1.flac", at(5, 3), "Symfonium"), ("gone.flac", at(5, 4), "")]
    out = wrapped.build(history, SONGS, 2026, NOW)
    t = out["totals"]
    assert t["plays"] == 33 and t["songs"] == 3 and t["albums"] == 2
    assert t["minutes"] == round((30 * 180 + 240 + 120) / 60)  # a song that's gone isn't timed
    assert out["sources"] == {"imported": 1, "here": 32}
    assert [(a["name"], a["plays"]) for a in out["top_artists"]] == [("Ann", 31), ("Bob", 2)]  # a feature counts for both
    assert out["top_songs"][0]["title"] == "One" and out["top_songs"][0]["cover"] == {"path": "a/1.flac", "hash": "h1"}
    assert out["top_albums"][0]["name"] == "First" and out["top_albums"][0]["plays"] == 31
    assert out["year"] == 2026 and out["preview"] and not out["complete"] and out["through"] == "2026-12-16"
    assert out["playlist"][0] == "a/1.flac" and "gone.flac" not in out["playlist"]


def test_genres_are_one_however_they_are_spelled_and_shared_out_of_every_play():
    history = filler(30) + [("b/1.flac", at(6, 1), ""), ("c/1.flac", at(6, 2), "")]
    out = wrapped.build(history, SONGS, 2026, NOW)
    names = {g["name"].lower().replace(" ", "-"): g for g in out["top_genres"]}
    assert names["jazz"]["plays"] == 30 and names["hip-hop"]["plays"] == 2  # "Hip Hop" and "Hip-Hop" are one
    assert names["jazz"]["share"] == round(30 / 32, 3)


def test_only_this_year_and_nothing_after_now():
    history = filler(30) + [("b/1.flac", at(12, 31, 12, year=2025), ""), ("b/1.flac", at(12, 20), "")]
    out = wrapped.build(history, SONGS, 2026, NOW)
    assert out["totals"]["plays"] == 30  # last year's play and one "from the future" aren't counted


def test_months_hours_days_and_streaks_on_your_own_clock():
    # 3 am UTC on April 1 is 10 pm on March 31 in Chicago.
    history = filler(30, month=6) + [("a/1.flac", at(4, 1, 3), "")]
    utc = wrapped.build(history, SONGS, 2026, NOW)
    chicago = wrapped.build(history, SONGS, 2026, NOW, "America/Chicago")
    assert utc["months"][3] == 1 and chicago["months"][2] == 1
    assert utc["hours"][3] == 1 and chicago["hours"][22] == 1
    assert utc["totals"]["streak"] == 30 and utc["totals"]["days"] == 31
    assert chicago["top_day"]["plays"] == 1


def test_new_to_you_and_your_find_of_the_year():
    before = [("a/1.flac", at(6, 1, year=2025), "")]
    history = before + filler(30) + [("c/1.flac", at(7, d), "") for d in (1, 2, 3)]
    out = wrapped.build(history, SONGS, 2026, NOW)
    assert out["totals"]["new_songs"] == 1 and out["totals"]["new_artists"] == 1  # Cleo; Ann was heard last year
    assert out["top_new_artist"]["name"] == "Cleo" and out["top_new_artist"]["plays"] == 3
    once = wrapped.build(before + filler(30) + [("c/1.flac", at(7, 1), "")], SONGS, 2026, NOW)
    assert once["top_new_artist"] is None  # one play isn't a find


def test_the_song_you_kept_coming_back_to_and_on_repeat():
    loyal = [("b/1.flac", at(m, 10), "") for m in range(1, 7)]  # six months, once each
    burst = [("c/1.flac", at(9, 7, h), "") for h in range(1, 8)]  # seven plays in one week of September
    out = wrapped.build(filler(30) + loyal + burst, SONGS, 2026, NOW)
    assert out["loyal"]["title"] == "Three" and out["loyal"]["months"] == 6
    assert out["repeat"]["title"] == "Four" and out["repeat"]["week_plays"] == 7 and out["repeat"]["week"] == "2026-09-07"
    quiet = wrapped.build([("a/1.flac", at(3, 1) + i * 7 * 86400, "") for i in range(30)], SONGS, 2026, NOW)
    assert quiet["repeat"] is None  # once a week isn't on repeat


def test_the_longest_session_ends_at_a_long_pause():
    run = [("a/1.flac", at(8, 1, 20) + i * 180, "") for i in range(10)]  # ten songs, three minutes apart
    later = [("a/1.flac", at(8, 1, 23), "")]  # three hours later: another session
    out = wrapped.build(filler(30) + run + later, SONGS, 2026, NOW)
    assert out["session"]["songs"] == 10 and out["session"]["minutes"] == round((9 * 180 + 180) / 60)
    assert out["session"]["start"] == at(8, 1, 20)


def test_last_year_to_compare_only_when_it_has_a_story():
    history = filler(30, path="b/1.flac", year=2025) + filler(30)
    out = wrapped.build(history, SONGS, 2026, NOW)
    last = out["last_year"]
    assert last["plays"] == 30 and last["top_artist"] == "Bob" and last["top_song"] == "Three" and last["kept_artists"] == 0
    assert wrapped.build(filler(5, year=2025) + filler(30), SONGS, 2026, NOW)["last_year"] is None


def test_a_short_first_year_and_favourites_made_this_year():
    fresh = [("a/1.flac", NOW - 20 * 86400 + i * 3600, "") for i in range(30)]
    out = wrapped.build(fresh, SONGS, 2026, NOW, stars={"a/1.flac": at(12, 1), "b/1.flac": at(5, 5, year=2025)})
    assert out["short"] and out["since"] == "2026-11-26"
    assert out["totals"]["favourites"] == 1  # last year's favourite isn't this year's
    assert not wrapped.build(filler(30), SONGS, 2026, NOW)["short"]


def test_january_shows_the_whole_year_before():
    out = wrapped.build(filler(30), SONGS, 2026, at(1, 10, year=2027))
    assert out["complete"] and out["through"] == "2026-12-31"


def test_known_zone():
    assert wrapped.known_zone("America/Chicago") and not wrapped.known_zone("Mars/Base") and not wrapped.known_zone("../etc")


# ---- Through the API --------------------------------------------------------------------------------

@pytest.fixture
def env(album_dir, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stats_routes, "now", lambda: NOW)
    config = tmp_path / "config"
    app = create_app(Settings(music_dir=album_dir, config_dir=config))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):  # the index scans in the background
            if c.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        yield c, config


def songs_of(c):
    return [t["path"] for t in c.get("/api/search", params={"q": "Fixture Album"}).json()["tracks"]]


def add_plays(store_file, paths, n=30):
    """A month of plays (one a day in March), straight into a listening history."""
    Listening(store_file).add_history([(paths[i % len(paths)], at(3, 1) + i * 86400) for i in range(n)], "test")


def test_wrapped_through_the_api(env):
    c, config = env
    assert c.get("/api/wrapped").status_code == 404  # nothing played yet
    assert c.get("/api/yours").json()["wrapped"] is None
    paths = songs_of(c)
    add_plays(config / "listening.sqlite3", paths)
    w = c.get("/api/wrapped", params={"zone": "America/Chicago"}).json()
    assert w["year"] == 2026 and w["preview"] and w["totals"]["plays"] == 30 and not w["hidden"]
    assert w["top_songs"][0]["track"]["path"] == w["top_songs"][0]["path"] and w["top_songs"][0]["track"]["format"]
    assert len(w["top_tracks"]) == len(paths) and "playlist" not in w
    assert c.get("/api/wrapped", params={"zone": "x" * 65}).status_code == 422
    assert c.get("/api/wrapped", params={"zone": "Not/AZone"}).status_code == 200  # falls back to the mixes' clock

    teaser = c.get("/api/yours").json()["wrapped"]
    assert teaser == {"year": 2026, "preview": True, "open_until": "2027-01-31"}
    assert c.get("/api/stats").json()["wrapped"] == teaser

    # Hidden from Home, still on the Stats page; and back.
    assert c.put("/api/wrapped/hidden", params={"hidden": True}).json() == {"year": 2026, "hidden": True}
    assert c.get("/api/yours").json()["wrapped"] is None and c.get("/api/stats").json()["wrapped"] == teaser
    assert c.get("/api/wrapped").json()["hidden"]
    c.put("/api/wrapped/hidden", params={"hidden": False})
    assert c.get("/api/yours").json()["wrapped"] == teaser

    # The top songs as a playlist: saved again, it's the same playlist, updated.
    first = c.post("/api/wrapped/playlist").json()
    assert first["name"] == "Your Top Songs 2026" and first["songs"] == len(paths)
    again = c.post("/api/wrapped/playlist").json()
    assert again["id"] == first["id"]
    mine = [p for p in c.get("/api/yours").json()["playlists"] if p["name"] == "Your Top Songs 2026"]
    assert len(mine) == 1 and mine[0]["tracks"] == len(paths)


def test_wrapped_is_closed_outside_its_season(env, monkeypatch):
    c, config = env
    add_plays(config / "listening.sqlite3", songs_of(c))
    monkeypatch.setattr(stats_routes, "now", lambda: at(6, 1))
    assert c.get("/api/wrapped").status_code == 404
    assert c.get("/api/yours").json()["wrapped"] is None
    assert c.put("/api/wrapped/hidden").status_code == 404
    assert c.post("/api/wrapped/playlist").status_code == 404
    monkeypatch.setattr(stats_routes, "now", lambda: at(1, 20, year=2027))  # January: last year's, still open
    assert c.get("/api/wrapped").json()["complete"]


def test_each_person_sees_only_their_own_year(env):
    c, config = env
    add_plays(config / "listening.sqlite3", songs_of(c))
    made = c.post("/api/people", json={"name": "Robin", "username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "robin", "password": PASSWORD})
    assert c.get("/api/wrapped").status_code == 404  # the owner's plays aren't Robin's
    assert c.get("/api/yours").json()["wrapped"] is None


def test_stats_splits_genres_written_in_one_tag():
    """"Rap, Hip-Hop" in one genre tag is two genres in Stats and Wrapped, as everywhere else."""
    from codetta.core.subsonic import Catalog

    cat = Catalog([("x/1.flac", 1, 0.0, {"tags": {"title": ["T"], "artist": ["A"], "album": ["B"], "genre": ["Rap, Hip-Hop; Soul"]},
                                          "duration": 100})])
    assert stats_routes.song_infos(cat)["x/1.flac"].genres == ("Rap", "Hip-Hop", "Soul")


def test_the_week_of_on_repeat_starts_on_your_own_monday():
    # Sunday 11 pm in Chicago is Monday in UTC: the week it falls in depends on the clock.
    sunday_night = datetime(2026, 9, 6, 23, 0, tzinfo=ZoneInfo("America/Chicago")).timestamp()
    burst = [("c/1.flac", sunday_night + i * 60, "") for i in range(9)]  # more than the filler's seven a week
    assert wrapped.build(filler(30) + burst, SONGS, 2026, NOW, "America/Chicago")["repeat"]["week"] == "2026-08-31"
    assert wrapped.build(filler(30) + burst, SONGS, 2026, NOW)["repeat"]["week"] == "2026-09-07"
