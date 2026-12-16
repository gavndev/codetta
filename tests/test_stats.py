"""Stats: your listening in numbers (core/stats.py), bringing in a ListenBrainz history
(core/lbimport.py), and both through the page's API (routes/stats.py)."""

import json
import time
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from codetta.core import lbimport
from codetta.core.listening import Listening
from codetta.core.stats import DAY, SongInfo, streaks, summarize, timeline
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC).timestamp()  # a Wednesday afternoon

SONGS = {
    "a/1.flac": SongInfo("One", ("Ann",), "First", "al-1", "Ann", ("Jazz",), 180.0),
    "a/2.flac": SongInfo("Two", ("Ann", "Bob"), "First", "al-1", "Ann", ("Jazz", "Soul"), 240.0),
    "b/1.flac": SongInfo("Three", ("Bob",), "Second", "al-2", "Bob", ("soul",), 120.0),
}


def plays(*rows):
    return sorted(((p, NOW - ago * DAY, c) for p, ago, c in rows), key=lambda r: r[1])


def test_tops_totals_and_the_period_before():
    history = plays(("a/1.flac", 0.1, ""), ("a/1.flac", 1, ""), ("a/2.flac", 2, "Symfonium"), ("b/1.flac", 3, ""),
                    ("b/1.flac", 9, ""), ("gone.flac", 1, ""))
    out = summarize(history, SONGS, NOW, "week")
    assert out["totals"] == {"plays": 5, "minutes": 12, "songs": 3, "artists": 2, "albums": 2, "days": 4, "new_artists": 1}
    assert out["previous"] == {"plays": 1, "minutes": 2}
    assert [(a["name"], a["plays"]) for a in out["top_artists"]] == [("Ann", 3), ("Bob", 2)]  # a feature counts for both
    assert [a["name"] for a in out["top_artists"] if a["new"]] == ["Ann"]  # Bob was heard nine days ago
    assert [(a["name"], a["plays"]) for a in out["top_albums"]] == [("First", 3), ("Second", 1)]
    assert out["top_songs"][0] == {"path": "a/1.flac", "title": "One", "artist": "Ann", "album": "First", "plays": 2, "cover": None}
    assert [(g["name"].lower(), g["plays"]) for g in out["top_genres"]] == [("jazz", 3), ("soul", 2)]  # "soul" and "Soul" are one
    assert {c["name"]: c["plays"] for c in out["clients"]} == {"Codetta": 4, "Symfonium": 1}
    assert sum(out["hours"]) == sum(out["weekdays"]) == 5  # a song that's gone still counts on the clock


def test_a_week_is_seven_whole_days_on_your_own_clock():
    # 23:30 UTC on Dec 2 is Dec 3 for someone two hours east: inside their week, outside UTC's.
    late = datetime(2026, 12, 2, 23, 30, tzinfo=UTC).timestamp()
    history = [("a/1.flac", late, "")]
    assert summarize(history, SONGS, NOW, "week", tz=0)["totals"]["plays"] == 0
    east = summarize(history, SONGS, NOW, "week", tz=120)
    assert east["totals"]["plays"] == 1 and east["hours"][1] == 1 and east["weekdays"][3] == 1  # 01:30 on a Thursday
    points = east["timeline"]["points"]
    assert len(points) == 7 and points[0] == {"date": "2026-12-03", "plays": 1} and points[-1]["date"] == "2026-12-09"
    assert sum(p["plays"] for p in points) == east["totals"]["plays"]


def test_timeline_by_day_then_by_month():
    history = plays(("a/1.flac", 0, ""), ("a/1.flac", 40, ""), ("a/1.flac", 400, ""))
    month = summarize(history, SONGS, NOW, "month")["timeline"]
    assert month["unit"] == "day" and len(month["points"]) == 30 and month["points"][-1]["plays"] == 1
    year = summarize(history, SONGS, NOW, "year")["timeline"]
    assert year["unit"] == "month" and [p["date"] for p in year["points"]][:2] == ["2025-12-01", "2026-01-01"]
    assert len(year["points"]) == 13 and sum(p["plays"] for p in year["points"]) == 2
    everything = summarize(history, SONGS, NOW, "all")
    assert everything["previous"] is None and everything["totals"]["plays"] == 3 and everything["totals"]["new_artists"] == 0
    assert everything["timeline"]["points"][0]["date"] == "2025-11-01"
    assert timeline([], 0.0, NOW, 0, "all")["points"] == [{"date": "2026-12-01", "plays": 0}]


def test_streaks():
    today = date(2026, 12, 9)
    d = lambda *days: {date(2026, 12, x) for x in days}  # noqa: E731
    assert streaks(d(1, 2, 3, 7, 8, 9), today) == {"current": 3, "longest": 3}
    assert streaks(d(1, 2, 3, 4, 8), today) == {"current": 1, "longest": 4}  # yesterday keeps it alive
    assert streaks(d(1, 2, 3), today) == {"current": 0, "longest": 3}
    assert streaks(set(), today) == {"current": 0, "longest": 0}


def test_nothing_played_and_an_unknown_period():
    out = summarize([], {}, NOW, "decade")
    assert out["period"] == "month" and out["totals"]["plays"] == 0 and out["first_play"] is None
    assert out["peak_hour"] is None and out["peak_day"] is None and out["top_artists"] == []


# ---- Bringing in a ListenBrainz history ----------------------------------------------------------------

TRACKS = [
    ("a/1.flac", {"tags": {"title": ["One"], "artist": ["Ann"], "album": ["First"], "musicbrainz_trackid": ["AAAA-1"]}}),
    ("a/2.flac", {"tags": {"title": ["Two"], "artist": ["Ann & Bob"], "album": ["First"]}}),
]


def listen(at, title="One", artist="Ann", **extra):
    return {"listened_at": at, "track_metadata": {"track_name": title, "artist_name": artist, **extra}}


class FakeListens:
    """ListenBrainz's listens API: pages of ``page`` listens, newest first, older than ``max_ts``."""

    def __init__(self, listens, page=2, first=None):
        self.listens = sorted(listens, key=lambda x: -x["listened_at"] if isinstance(x["listened_at"], int) else -650_000)
        self.page, self.first, self.urls, self.headers = page, list(first or []), [], []

    def __call__(self, url, headers):
        self.urls.append(url)
        self.headers.append(headers)
        if self.first:
            return self.first.pop(0)
        max_ts = int(url.split("max_ts=")[1]) if "max_ts=" in url else None
        older = [x for x in self.listens if max_ts is None or not isinstance(x["listened_at"], int) or x["listened_at"] < max_ts]
        if max_ts is not None and max_ts <= 650_000:
            older = [x for x in older if isinstance(x["listened_at"], int)]
        return 200, json.dumps({"payload": {"listens": older[:self.page]}}).encode()


def run(get, store, token="tok"):
    job = lbimport.ImportJob()
    naps = []
    lbimport.run(job, "sam jam", token, get, lbimport.Matcher(TRACKS), store, sleep=naps.append)
    return job, naps


def test_import_goes_as_fast_as_listenbrainz_allows(tmp_path, monkeypatch):
    """No fixed pause between pages: it waits only when the requests it was given have run out."""
    monkeypatch.setattr(lbimport, "PAGE", 1)
    answers = iter([{"x-ratelimit-remaining": "12", "x-ratelimit-reset-in": "7"},
                    {"x-ratelimit-remaining": "1", "x-ratelimit-reset-in": "7"},
                    {"x-ratelimit-remaining": "0", "x-ratelimit-reset-in": "4"},
                    {"x-ratelimit-remaining": "30", "x-ratelimit-reset-in": "10"},
                    {"x-ratelimit-remaining": "29", "x-ratelimit-reset-in": "9"}])
    listens = FakeListens([listen(900_000), listen(800_000), listen(700_000)])
    listens.page = 1

    def get(url, headers):
        status, body = listens(url, headers)
        return (429, b"", next(answers)) if len(listens.urls) == 3 else (status, body, next(answers))

    job, naps = run(get, Listening(tmp_path / "l.sqlite3"))
    assert job.state == "done" and job.read == 3
    assert naps == [7.5, 4.5]  # nothing after the first page; then out of requests, and told so with a 429
    assert lbimport.wait_for({}) is None and lbimport.wait_for({"x-ratelimit-remaining": "?"}) is None
    assert lbimport.wait_for({"x-ratelimit-remaining": "0", "x-ratelimit-reset-in": "9999"}) == 60


def test_pages_are_asked_for_compressed(monkeypatch):
    import gzip

    from codetta.core import listenbrainz as lb

    class Answer:
        status, headers = 200, {"Content-Encoding": "gzip", "X-RateLimit-Remaining": "29"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return gzip.compress(b"x" * 5000)[:n]

    asked = []
    monkeypatch.setattr(lb._OPENER, "open", lambda req, timeout: asked.append(req) or Answer())
    status, body, info = lb.http_get(lb.API + "/user/sam/listens", {"Authorization": "Token t"}, limit=1000)
    assert (status, body, info["x-ratelimit-remaining"]) == (200, b"x" * 1000, "29")  # never more than the limit
    assert asked[0].get_header("Accept-encoding") == "gzip" and asked[0].get_method() == "GET"
    with pytest.raises(ValueError):
        lb.http_get("https://elsewhere.example/1/user/sam/listens", {})


def test_import_matches_pages_and_never_adds_a_play_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(lbimport, "PAGE", 2)
    store = Listening(tmp_path / "l.sqlite3")
    store.played("a/1.flac", when=1_000_000)  # a play Codetta counted, and sent to ListenBrainz itself
    get = FakeListens([
        listen(1_000_030),  # that same play
        listen(900_000, "Wrong title", "Somebody", additional_info={"recording_mbid": "aaaa-1"}),  # by its MusicBrainz ID
        listen(800_000, "two", "Bob", release_name="First"),  # by title and one of its artists
        listen(700_000, "Not in the library", "Ann"),
        {"listened_at": "soon", "track_metadata": {}},
        listen(600_000, "One", "Ann", mbid_mapping={"recording_mbid": "zzzz"}),
    ], first=[(429, b"")])
    job, naps = run(get, store)
    assert (job.state, job.read, job.matched, job.added, job.oldest) == ("done", 5, 4, 3, 600_000)
    assert naps[0] == lbimport.SLOW_DOWN and lbimport.PAUSE in naps  # waits when asked, and between pages
    assert "/user/sam%20jam/listens?count=2" in get.urls[0] and get.headers[0] == {"Authorization": "Token tok"}
    assert [u.split("max_ts=")[1] for u in get.urls[2:]] == ["900000", "700000", "600000"]
    assert store.history_from("ListenBrainz") == 3
    assert [(p, c) for p, _, c in store.play_history()] == [("a/1.flac", "ListenBrainz"), ("a/2.flac", "ListenBrainz"),
                                                            ("a/1.flac", "ListenBrainz"), ("a/1.flac", "")]
    assert store.marks()["s"]["a/1.flac"].plays == 1  # the all-time counts music apps see stay as they were
    again, _ = run(FakeListens(get.listens), store)
    assert again.matched == 4 and again.added == 0  # a second import adds nothing
    assert store.remove_history("ListenBrainz") == 3 and len(store.play_history()) == 1


@pytest.mark.parametrize(("answer", "says"), [
    ((404, b""), "no user called"), ((401, b""), "didn't accept your token"), ((500, b""), "answered 500"),
    ((200, b"<html>"), "wasn't a list of listens"),
])
def test_import_says_what_went_wrong(tmp_path, answer, says):
    job, _ = run(FakeListens([], first=[answer]), Listening(tmp_path / "l.sqlite3"), token="")
    assert job.state == "failed" and says in job.error and job.finished


def test_import_stops_when_asked_and_when_listenbrainz_repeats_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(lbimport, "PAGE", 2)
    store = Listening(tmp_path / "l.sqlite3")
    job = lbimport.ImportJob()
    job.stop.set()
    lbimport.run(job, "sam", "", FakeListens([listen(5)]), lbimport.Matcher(TRACKS), store, sleep=lambda s: None)
    assert job.state == "done" and job.read == 0
    same = json.dumps({"payload": {"listens": [listen(5), listen(5)]}}).encode()
    stuck, _ = run(lambda url, headers: (200, same), store)  # the same page for ever
    assert stuck.state == "done" and stuck.read == 4
    junk = json.dumps({"payload": {"listens": [{"listened_at": None}, {}]}}).encode()
    assert run(lambda url, headers: (200, junk), store)[0].state == "done"  # nothing with a time in it: nothing to follow


# ---- Through the page's API ----------------------------------------------------------------------------


class FakeLB:
    def __init__(self):
        self.listens = []

    def __call__(self, url, headers, body):
        if url.endswith("/validate-token"):
            return 200, json.dumps({"valid": True, "user_name": "sam"}).encode()
        if "/listens" in url:
            max_ts = int(url.split("max_ts=")[1]) if "max_ts=" in url else None
            return 200, json.dumps({"payload": {"listens": [x for x in self.listens if max_ts is None or x["listened_at"] < max_ts]}}).encode()
        return 200, b'{"status": "ok"}'


@pytest.fixture
def env(album_dir, tmp_path):  # noqa: F811
    lb = FakeLB()
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"), listenbrainz_post=lb)
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):  # the index scans in the background
            if c.get("/api/search", params={"q": "opening"}).json().get("tracks"):
                break
            time.sleep(0.05)
        yield c, lb


def wait(c):
    for _ in range(100):
        d = c.get("/api/stats/import").json()
        if d["job"] and d["job"]["state"] != "running":
            return d
        time.sleep(0.05)
    raise AssertionError("the import never finished")


def test_stats_page_and_listenbrainz_import(env):
    c, lb = env
    empty = c.get("/api/stats").json()
    assert empty["totals"]["plays"] == 0 and empty["import"] == {
        "available": False, "has_token": False, "user_name": "", "imported": 0, "job": None,
        "lastfm": {"available": False, "connected": False, "user_name": "", "imported": 0, "job": None}}
    assert c.get("/api/stats", params={"period": "decade"}).status_code == 422
    assert c.get("/api/stats", params={"tz": 5000}).status_code == 422
    assert c.post("/api/stats/import").status_code in (403, 409)  # ListenBrainz isn't switched on yet

    c.put("/api/connections", json={"enabled": {"listenbrainz": True}})
    assert c.put("/api/listenbrainz", json={"token": "abcd-1234-abcd-1234-abcd"}).status_code == 200
    now = int(time.time())
    lb.listens = [listen(now - 3600, "opening", "Coda Tester"), listen(now - 2 * 86400, "Middle", "Coda Tester"),
                  listen(now - 3 * 86400, "Nothing like it", "Nobody")]
    assert c.post("/api/stats/import").json()["job"]["state"] in ("running", "done")
    done = wait(c)
    assert done["job"]["read"] == 3 and done["job"]["matched"] == 2 and done["job"]["added"] == 2 and done["imported"] == 2
    week = c.get("/api/stats", params={"period": "week", "tz": 0}).json()
    assert week["totals"]["plays"] == 2 and week["totals"]["songs"] == 2 and week["import"]["user_name"] == "sam"
    top = week["top_songs"][0]
    assert top["path"].startswith("Coda Tester/Fixture Album/") and top["track"]["path"] == top["path"] and top["track"]["format"]
    assert week["clients"] == []  # ListenBrainz kept the record; nothing was played "with" it
    gone = c.delete("/api/stats/import").json()
    assert gone["removed"] == 2 and gone["imported"] == 0 and gone["job"] is None
    assert c.get("/api/stats").json()["totals"]["plays"] == 0
