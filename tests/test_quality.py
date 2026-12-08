"""Audio quality badges: Hi-Res / Lossless / format and bitrate, per song and per album (its lowest song)."""

import shutil
import time

from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.quality import album_quality, quality
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


def label(**track):
    return (q := quality(track)) and (q["tier"], q["label"])


def test_lossless_and_hi_res():
    assert label(format="flac", bits=16, sample_rate=44100) == ("lossless", "Lossless")
    assert label(format="flac", bits=24, sample_rate=44100) == ("hires", "Hi-Res")  # 24-bit is above CD quality
    assert label(format="flac", bits=16, sample_rate=96000) == ("hires", "Hi-Res")
    assert label(format="flac", bits=16, sample_rate=48000) == ("lossless", "Lossless")  # 48 kHz alone isn't hi-res
    assert label(format="wav", bits=16, sample_rate=44100) == ("lossless", "Lossless")
    assert label(format="m4a", codec="alac", bits=24, sample_rate=96000) == ("hires", "Hi-Res")
    assert label(format="dsf", sample_rate=2822400) == ("hires", "Hi-Res")
    assert quality({"format": "flac", "bits": 24, "sample_rate": 96000})["detail"] == "FLAC · 24-bit · 96 kHz"


def test_lossy_shows_format_and_bitrate():
    assert label(format="mp3", bitrate=320000, sample_rate=44100) == ("lossy", "MP3 320")
    assert label(format="m4a", codec="mp4a.40.2", bitrate=256000) == ("lossy", "AAC 256")
    assert label(format="opus", bitrate=128000) == ("lossy", "Opus 128")
    assert label(format="mp3") == ("lossy", "MP3")  # no bitrate known
    assert label(format="wma", codec="Windows Media Audio 9 Lossless") == ("lossless", "Lossless")
    assert quality({"format": "mp3", "error": "unreadable"}) is None and quality({}) is None


def test_an_album_shows_its_lowest_song():
    hires, cd = quality({"format": "flac", "bits": 24, "sample_rate": 96000}), quality({"format": "flac", "bits": 16, "sample_rate": 44100})
    mp3_320, mp3_192 = quality({"format": "mp3", "bitrate": 320000}), quality({"format": "mp3", "bitrate": 192000})
    assert album_quality([hires, hires])["label"] == "Hi-Res" and not album_quality([hires, hires])["mixed"]
    assert album_quality([hires, cd]) | {} == {**cd, "mixed": True}
    assert album_quality([cd, mp3_320, mp3_192])["label"] == "MP3 192"
    assert album_quality([None]) is None


def test_the_album_page_lists_its_songs_with_badges(tmp_path):
    music = tmp_path / "music"
    (music / "Artist/Album").mkdir(parents=True)
    engine = MetadataEngine()
    for n in (2, 1):  # written out of order: the page follows the track numbers
        p = music / f"Artist/Album/0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", p)
        engine.update_tags(p, {"title": f"Song {n}", "artist": "Artist", "album": "Album", "albumartist": "Artist", "tracknumber": str(n)})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        for _ in range(200):
            albums = c.get("/api/yours", params={"view": "albums"}).json()["albums"]
            if albums:
                break
            time.sleep(0.05)
        a = albums[0]
        d = c.get("/api/yours", params={"view": "album", "album": a["id"]}).json()
        assert d["name"] == "Album" and d["album"]["folder"] == "Artist/Album"
        assert [t["tags"]["title"][0] for t in d["tracks"]] == ["Song 1", "Song 2"]
        assert all(t["quality"]["tier"] in ("lossless", "hires") for t in d["tracks"])
        assert d["album"]["quality"]["tier"] in ("lossless", "hires")
        assert d["album"]["facts"]["labels"] == [] and d["album"]["facts"]["discs"] == 0  # what the tag row shows (core/albumfacts.py)
        assert c.get("/api/yours", params={"view": "album", "album": "a-nope"}).status_code == 404
