"""Animated covers: Apple Music's motion covers found, kept and taken away; your own cover.mp4."""

from __future__ import annotations

import shutil

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.motioncovers import MotionCovers, download_save, is_video, motion_url, pick_stream, whole_file
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

STREAM = "https://mvod.itunes.apple.com/itunes-assets/HLSMusic112/v4/ab/cd/P1_default.m3u8"
PAGE = ('<script>{"videoArtwork":{"dictionary":{"motionDetailSquare":{"previewFrame":{"url":"https://is1-ssl.mzstatic.com/x.png"},'
        f'"video":"{STREAM}"}}}},"tallVideoArtwork":{{"dictionary":{{"motionDetailTall":{{"video":'
        '"https://mvod.itunes.apple.com/itunes-assets/tall.m3u8"}}}}}}</script>')
MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=279291,CODECS="avc1.64001f",RESOLUTION=360x360
P1_360.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1431389,CODECS="hvc1.2.20000000.L123.B0",RESOLUTION=768x768
P1_hevc_768.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2611444,CODECS="avc1.64001f",RESOLUTION=960x960
P1_960.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2276252,CODECS="avc1.64001f",RESOLUTION=768x768
P1_768.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2400000,CODECS="avc1.64001f",RESOLUTION=768x768
P1_768_heavy.m3u8
"""
MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 2000  # enough of an MP4 to be taken for one


def test_the_square_motion_cover_is_found_in_the_page():
    assert motion_url(PAGE) == STREAM
    assert motion_url("<html>no motion here</html>") is None
    # Only ever Apple's own video host, over https.
    assert motion_url(PAGE.replace("https://mvod.itunes.apple.com", "https://evil.example")) is None
    assert motion_url(PAGE.replace("https://mvod", "http://mvod")) is None


def test_the_h264_version_just_big_enough_is_kept():
    base = STREAM
    assert pick_stream(MASTER, base).endswith("/P1_768.m3u8")  # not HEVC, not 960, the lighter of two 768s
    only_small = "\n".join(MASTER.splitlines()[:3])
    assert pick_stream(only_small, base).endswith("/P1_360.m3u8")  # the biggest there is
    assert pick_stream("#EXTM3U\n", base) is None
    assert pick_stream(MASTER.replace("P1_768.m3u8", "https://evil.example/x.m3u8"), base).endswith("/P1_768_heavy.m3u8")


class FakeApple:
    def __init__(self, albums=None, page=PAGE, master=MASTER, save_ok=True):
        self.albums = albums if albums is not None else [{"title": "Quiet Harbour", "artist": "Northern Lights",
                                                          "url": "https://music.apple.com/us/album/quiet-harbour/123?uo=4"}]
        self.page, self.master, self.save_ok = page, master, save_ok
        self.calls: list[str] = []

    def find(self, album, artist):
        self.calls.append(f"search {artist} - {album}")
        return self.albums

    def fetch(self, url):
        self.calls.append(url)
        if "music.apple.com" in url:
            return self.page
        return self.master

    def save(self, url, dest):
        self.calls.append(f"save {url}")
        if self.save_ok:
            dest.write_bytes(MP4)
        return self.save_ok


def motion(tmp_path, fake, on=True):
    return MotionCovers(tmp_path / "motion", lambda: on, fake.find, fake.fetch, fake.save)


MEDIA = """#EXTM3U
#EXT-X-VERSION:7
#EXT-X-MAP:URI="P1_video_768x768.mp4",BYTERANGE="895@0"
#EXTINF:2.8,
#EXT-X-BYTERANGE:622920@895
P1_video_768x768.mp4
#EXTINF:2.8,
#EXT-X-BYTERANGE:717742@623815
P1_video_768x768.mp4
"""
VARIANT = "https://mvod.itunes.apple.com/assets/P1_video_768x768.m3u8"


def test_apples_byte_ranged_video_is_one_file_to_download():
    """Docker's ffmpeg is a small build that can't download, so Apple's video is fetched over plain https."""
    assert whole_file(MEDIA, VARIANT) == "https://mvod.itunes.apple.com/assets/P1_video_768x768.mp4"
    assert whole_file(MEDIA.replace("P1_video_768x768.mp4\n#EXTINF", "other.mp4\n#EXTINF", 1), VARIANT) is None
    assert whole_file(MEDIA.replace("P1_video", "https://evil.example/P1_video"), VARIANT) is None


def test_the_one_file_is_saved_only_if_its_a_video(tmp_path):
    mp4 = b"\0\0\0\x18ftypmp42" + b"\0" * 2000
    dest = tmp_path / "k.mp4"
    assert download_save(lambda u: MEDIA, lambda u: mp4, VARIANT, dest) and dest.read_bytes() == mp4
    other = tmp_path / "o.mp4"
    assert not download_save(lambda u: MEDIA, lambda u: b"<html>nope</html>", VARIANT, other)
    assert not other.exists() and not list(tmp_path.glob("*.part"))


def test_apples_cover_is_fetched_once_and_kept(tmp_path):
    fake = FakeApple()
    m = motion(tmp_path, fake)
    assert m.apple("Northern Lights", "Quiet Harbour") is None  # not kept yet, and not asked to look
    assert fake.calls == []
    hit = m.apple("Northern Lights", "Quiet Harbour", fetch=True)
    assert hit and is_video(hit)
    assert "https://music.apple.com/us/album/quiet-harbour/123" in fake.calls  # without ?uo=4
    assert any(c.startswith("save ") and c.endswith("/P1_768.m3u8") for c in fake.calls)
    fake.calls.clear()
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) == hit
    assert fake.calls == []  # kept: Apple isn't asked again


def test_nothing_is_asked_with_the_connection_off(tmp_path):
    fake = FakeApple()
    m = motion(tmp_path, fake, on=False)
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    assert fake.calls == []


def test_another_album_with_a_similar_name_isnt_taken(tmp_path):
    fake = FakeApple(albums=[{"title": "Quiet Harbour Live", "artist": "Northern Lights", "url": "https://music.apple.com/us/album/x/1"},
                             {"title": "Quiet Harbour", "artist": "Someone Else", "url": "https://music.apple.com/us/album/y/2"}])
    m = motion(tmp_path, fake)
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    assert not any("music.apple.com" in c for c in fake.calls)


def test_an_edition_of_the_same_album_is_taken(tmp_path):
    fake = FakeApple(albums=[{"title": "Quiet Harbour (Deluxe Edition)", "artist": "Northern Lights",
                              "url": "https://music.apple.com/us/album/quiet-harbour/9"}])
    assert motion(tmp_path, fake).apple("Northern Lights", "Quiet Harbour", fetch=True)


def test_an_album_apple_has_none_for_is_remembered(tmp_path):
    fake = FakeApple(page="<html>a page without a motion cover</html>")
    m = motion(tmp_path, fake)
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    fake.calls.clear()
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    assert fake.calls == []  # believed for a month


def test_a_failed_download_leaves_nothing_and_is_tried_again_later(tmp_path):
    fake = FakeApple(save_ok=False)
    m = motion(tmp_path, fake)
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    assert not list((tmp_path / "motion").glob("*.mp4"))
    fake.calls.clear()
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    assert fake.calls == []  # not straight away: in an hour


def test_apple_being_unreachable_is_not_an_error(tmp_path):
    fake = FakeApple()

    def down(album, artist):
        raise OSError("no network")
    m = MotionCovers(tmp_path / "motion", lambda: True, down, fake.fetch, fake.save)
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None


def test_a_removed_match_stays_removed_until_allowed(tmp_path):
    fake = FakeApple()
    m = motion(tmp_path, fake)
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True)
    m.remove("Northern Lights", "Quiet Harbour")
    assert m.removed("Northern Lights", "Quiet Harbour")
    fake.calls.clear()
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True) is None
    assert fake.calls == []
    m.allow("Northern Lights", "Quiet Harbour")
    assert m.apple("Northern Lights", "Quiet Harbour", fetch=True)


def test_your_own_video_in_the_album_folder(tmp_path):
    album = tmp_path / "Album"
    disc = album / "CD1"
    disc.mkdir(parents=True)
    assert MotionCovers.own(disc) is None
    (album / "cover.mp4").write_bytes(b"<html>not a video</html>")
    assert MotionCovers.own(disc) is None  # named like one isn't enough
    (album / "cover.mp4").unlink()
    (album / "Cover.MP4").write_bytes(MP4)
    assert MotionCovers.own(disc) == album / "Cover.MP4"  # above a disc folder, any case
    (disc / "folder.webm").write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 100)
    assert MotionCovers.own(disc) == disc / "folder.webm"  # the disc's own first


def test_apples_comes_first_then_your_own(tmp_path):
    album = tmp_path / "Album"
    album.mkdir()
    (album / "cover.mp4").write_bytes(MP4)
    fake = FakeApple()
    m = motion(tmp_path, fake)
    assert m.find(album, "Northern Lights", "Quiet Harbour") == (album / "cover.mp4", "own")  # Apple's not kept yet
    file, source = m.find(album, "Northern Lights", "Quiet Harbour", fetch=True)
    assert source == "apple" and file.parent == tmp_path / "motion"
    m.remove("Northern Lights", "Quiet Harbour")
    assert m.find(album, "Northern Lights", "Quiet Harbour") == (album / "cover.mp4", "own")


# --- The API -------------------------------------------------------------------------------------

ALBUM = "Northern Lights/Quiet Harbour (2019)"
SONG = f"{ALBUM}/01 Song.flac"


@pytest.fixture
def client(tmp_path):
    folder = tmp_path / "music" / ALBUM
    folder.mkdir(parents=True)
    shutil.copy2(FIXTURES_DIR / "sample.flac", folder / "01 Song.flac")
    MetadataEngine().update_tags(folder / "01 Song.flac", {"title": "Song", "artist": "Northern Lights",
                                                           "albumartist": "Northern Lights", "album": "Quiet Harbour"})
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False))
    with TestClient(app) as c:
        fake = FakeApple()
        m = app.state.motion
        m.find_albums, m.fetch_text, m.save = fake.find, fake.fetch, fake.save
        c.fake = fake
        c.folder = folder
        yield c


def test_api_no_animated_cover(client):
    assert client.get("/api/motion", params={"path": SONG, "fetch": True}).json() == {"src": None, "source": None, "removed": False}
    assert client.fake.calls == []  # the connection is off
    assert client.get("/api/motion/video", params={"path": SONG}).status_code == 404


def test_api_your_own_video_plays(client):
    (client.folder / "cover.mp4").write_bytes(MP4)
    got = client.get("/api/motion", params={"path": SONG}).json()
    assert got["source"] == "own" and got["src"].startswith("/api/motion/video?path=")
    res = client.get(got["src"])
    assert res.status_code == 200 and res.content == MP4 and res.headers["content-type"] == "video/mp4"
    assert "immutable" in res.headers["cache-control"]
    part = client.get(got["src"], headers={"Range": "bytes=0-11"})  # Safari plays video by ranges
    assert part.status_code == 206 and part.content == MP4[:12]


def test_api_apples_cover_and_taking_it_away(client):
    client.put("/api/connections", json={"enabled": {"applemotion": True}})
    assert client.get("/api/motion", params={"path": SONG}).json()["src"] is None  # not looked for unless asked
    got = client.get("/api/motion", params={"path": SONG, "fetch": True}).json()
    assert got["source"] == "apple"
    assert client.get(got["src"]).content == MP4
    gone = client.delete("/api/motion", params={"path": SONG}).json()
    assert gone == {"src": None, "source": None, "removed": True}
    back = client.put("/api/motion", params={"path": SONG}).json()
    assert back["removed"] is False


def test_api_stays_inside_the_library(client):
    assert client.get("/api/motion", params={"path": "../outside.flac"}).status_code in (400, 403, 404)
    assert client.get("/api/motion", params={"path": f"{ALBUM}/missing.flac"}).status_code == 404


def test_the_environment_can_switch_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CODETTA_APPLE_MOTION", "on")
    monkeypatch.setenv("CODETTA_WIKIPEDIA", "off")
    monkeypatch.setenv("CODETTA_MUSIC_DIR", str(tmp_path))
    monkeypatch.setenv("CODETTA_CONFIG_DIR", str(tmp_path / "config"))
    settings = Settings.from_env()
    settings.auth = False
    with TestClient(create_app(settings)) as c:
        found = {x["id"]: x for x in c.get("/api/connections").json()["connections"]}
    assert found["applemotion"]["enabled"] and found["applemotion"]["locked_by"] == "CODETTA_APPLE_MOTION"
    assert not found["wikipedia"]["enabled"] and found["wikipedia"]["locked_by"] == "CODETTA_WIKIPEDIA"


def test_the_kept_videos_stay_under_their_cap(tmp_path, monkeypatch):
    import os

    import codetta.core.motioncovers as mc
    monkeypatch.setattr(mc, "MAX_CACHE_BYTES", len(MP4) * 2)
    fake = FakeApple()
    m = motion(tmp_path, fake)
    for n, album in enumerate(["One", "Two", "Three"]):
        fake.albums = [{"title": album, "artist": "Northern Lights", "url": f"https://music.apple.com/us/album/x/{n}"}]
        assert m.apple("Northern Lights", album, fetch=True)
        os.utime(m._files("Northern Lights", album)[0], (1000 + n, 1000 + n))  # played in this order
    kept = {p.name for p in (tmp_path / "motion").glob("*.mp4")}
    assert len(kept) == 2 and m._files("Northern Lights", "One")[0].name not in kept  # the longest unplayed went


# --- Looking through the whole library (in the background) ----------------------------------------------

class FakeAppleMany(FakeApple):
    """Has an animated cover for every album it's asked about."""

    def find(self, album, artist):
        self.calls.append(f"search {artist} - {album}")
        return [{"title": album, "artist": artist, "url": f"https://music.apple.com/us/album/x/{len(self.calls)}"}]


def test_the_whole_library_is_looked_through_once(tmp_path):
    import threading

    fake = FakeAppleMany()
    m = motion(tmp_path, fake)
    m.remove("Northern Lights", "Taken Away")  # a wrong match you removed stays removed
    albums = [("Northern Lights", "One"), ("Northern Lights", "Two"), ("Northern Lights", "Taken Away"), ("", "No Artist")]
    assert m.look_through(albums, threading.Event(), pause=0) == 2
    assert [c for c in fake.calls if c.startswith("search")] == ["search Northern Lights - One", "search Northern Lights - Two"]
    assert m.apple("Northern Lights", "One") and m.apple("Northern Lights", "Two")  # kept: plays without asking
    fake.calls.clear()
    assert m.look_through(albums, threading.Event(), pause=0) == 0
    assert fake.calls == []  # found or known already: Apple isn't asked again


def test_looking_through_stops_when_asked_or_switched_off_or_nearly_full(tmp_path, monkeypatch):
    import threading

    import codetta.core.motioncovers as mc
    fake = FakeAppleMany()
    albums = [("Artist", f"Album {n}") for n in range(5)]
    stop = threading.Event()
    stop.set()
    assert motion(tmp_path / "a", fake).look_through(albums, stop, pause=0) == 0
    assert motion(tmp_path / "b", fake, on=False).look_through(albums, threading.Event(), pause=0) == 0
    assert fake.calls == []
    # Kept videos near their cap: the finder leaves the room to the covers you actually play.
    monkeypatch.setattr(mc, "MAX_CACHE_BYTES", int(len(MP4) * 2 / mc.FIND_FILL))
    assert motion(tmp_path / "c", fake).look_through(albums, threading.Event(), pause=0) == 2


def test_the_finder_asks_with_the_same_names_the_page_does(client):
    """The library's albums are looked up by the names /api/motion asks with, so what's found is what plays."""
    import threading
    import time

    client.put("/api/connections", json={"enabled": {"applemotion": True}})
    albums = []
    for _ in range(200):  # the library is read in the background
        albums = client.app.state.motion_albums()
        if albums:
            break
        time.sleep(0.05)
    assert albums == [("Northern Lights", "Quiet Harbour")]
    assert client.app.state.motion.look_through(albums, threading.Event(), pause=0) == 1
    got = client.get("/api/motion", params={"path": SONG}).json()  # a small cover: kept already, Apple isn't asked
    assert got["source"] == "apple"


MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


def test_adding_your_own_animated_cover(client):
    song = f"{ALBUM}/01 Song.flac"
    d = client.post("/api/motion/file", params={"path": song}, content=MP4, headers={"Content-Type": "video/mp4"}).json()
    assert d["source"] == "own" and d["src"]
    assert client.get(d["src"]).status_code == 200
    entry = client.get("/api/activity").json()[0]
    assert entry["message"].startswith("Added an animated cover") and entry["can_undo"]
    # Not a video: refused, nothing written.
    bad = client.post("/api/motion/file", params={"path": song}, content=b"<html>not a video</html>", headers={"Content-Type": "video/mp4"})
    assert bad.status_code == 422
    assert client.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    assert client.get("/api/motion", params={"path": song}).json()["src"] is None
