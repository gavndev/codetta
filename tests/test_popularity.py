"""Popular songs: the star beside an album's most played songs in Home (core/popularity.py, routes/popular.py)."""

import time

from fastapi.testclient import TestClient

from codetta.core.popularity import LB_URL, Popularity, Song, pick
from codetta.web.app import Settings, create_app
from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

IDS = [f"0000000{n}-aaaa-bbbb-cccc-dddddddddddd" for n in range(1, 10)]


def album(n=8, ids=True):
    return [Song(f"A/{i:02d}.flac", IDS[i - 1] if ids else "", f"Song {i}", "Band", "Record", i) for i in range(1, n + 1)]


def test_the_most_played_few_relative_to_the_album():
    counts = {f"A/{i:02d}.flac": c for i, c in enumerate([900, 50, 600, 30, 20, 240, 10, 5], 1)}
    assert pick(counts, 8) == ["A/01.flac", "A/03.flac"]  # about a third of the album: 2 of 8
    assert pick({"A/01.flac": 100, "A/02.flac": 90, "A/03.flac": 80}, 3) == ["A/01.flac"]
    assert pick({"A/01.flac": 100, "A/02.flac": 90}, 2) == []  # a single or two songs: no stars
    assert pick({"A/01.flac": 100}, 10) == []  # one song known: nothing to compare
    many = {f"A/{i:02d}.flac": 100 - i for i in range(30)}
    assert len(pick(many, 30)) == 5  # five at most


def test_listenbrainz_by_recording_id_kept_for_a_month(tmp_path):
    asked = []

    def post(url, body):
        asked.append((url, body))
        return [{"recording_mbid": m, "total_listen_count": [5000, 10, 3000, 20, 5, 1, 0, None][i], "total_user_count": 1}
                for i, m in enumerate(body["recording_mbids"])]

    pop = Popularity(tmp_path / "p.json", post, None)
    assert pop.album("al1", album(), listenbrainz=True, deezer=False) == ["A/01.flac", "A/03.flac"]
    assert asked[0][0] == LB_URL and len(asked[0][1]["recording_mbids"]) == 8
    again = Popularity(tmp_path / "p.json", post, None)  # kept on disk: not asked again
    assert again.album("al1", album(), listenbrainz=True, deezer=False) == ["A/01.flac", "A/03.flac"] and len(asked) == 1
    changed = album()[:7]  # a song removed since: asked again
    again.album("al1", changed, listenbrainz=True, deezer=False)
    assert len(asked) == 2


def test_deezer_for_albums_without_ids_and_a_failure_waits_a_day(tmp_path):
    urls = []

    def get(url):
        urls.append(url)
        if "/search/album" in url:
            return {"data": [{"id": 9, "title": "Record (Deluxe)", "artist": {"name": "Band"}}, {"id": 7, "title": "Record", "artist": {"name": "Band"}}]}
        return {"data": [{"title": "Song 1", "rank": 900000, "track_position": 1}, {"title": "Song 2 (Remastered)", "rank": 850000},
                         {"title": "Other", "rank": 10, "track_position": 3}, {"title": "x", "rank": 5, "track_position": 4}]}

    pop = Popularity(tmp_path / "p.json", None, get)
    assert pop.album("al2", album(4, ids=False), listenbrainz=True, deezer=True) == ["A/01.flac"]
    assert "/album/7/tracks" in urls[1]  # the exact title, not the Deluxe edition

    def down(*_):
        raise OSError("offline")
    broken = Popularity(tmp_path / "q.json", down, down)
    assert broken.album("al3", album(), listenbrainz=True, deezer=True) == []
    data = broken._albums["al3"]
    assert data["counts"] == {} and broken.known("al3", album()) == []  # asked again only after a day
    data["at"] = time.time() - 2 * 86400
    assert broken.known("al3", album()) is None


def test_the_route_is_off_until_switched_on(album_dir, tmp_path):  # noqa: F811
    asked = []

    def post(url, body):
        asked.append(body)
        return [{"recording_mbid": m, "total_listen_count": 100 * (i + 1)} for i, m in enumerate(body["recording_mbids"])]

    with TestClient(create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"), post_json=post)) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(200):
            albums = c.get("/api/yours").json()["albums"]
            if albums:
                break
            time.sleep(0.05)
        aid = c.get("/api/yours/album-of", params={"path": "Coda Tester/Fixture Album"}).json()["id"]
        assert c.get("/api/popular", params={"album": aid}).json() == {"on": False, "paths": []}
        c.put("/api/connections", json={"enabled": {"popular": True}})
        got = c.get("/api/popular", params={"album": aid}).json()
        assert got["on"] is True and isinstance(got["paths"], list)
        assert c.get("/api/popular", params={"album": "nope"}).status_code == 404
