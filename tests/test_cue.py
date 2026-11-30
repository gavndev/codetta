"""Albums as one file with a .cue sheet: reading cue sheets, spotting them, splitting them into
tracks (lossless cut at the exact sample, bit depth kept), tagging, and undoing the split."""

import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC

from codetta.core import cue
from codetta.web.app import Settings, create_app

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg isn't installed")

CUE = """﻿REM GENRE "Art Pop"
REM DATE 2006
CATALOG 0781484030020
PERFORMER "Joanna Newsom"
TITLE "Tones"
FILE "Tones.wav" WAVE
  TRACK 01 AUDIO
    TITLE "Low"
    PERFORMER "Joanna Newsom"
    ISRC USDC10600001
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    TITLE "Middle / Bridge"
    SONGWRITER "Someone Else"
    INDEX 00 00:01:70
    INDEX 01 00:02:00
  TRACK 03 AUDIO
    TITLE "High"
    INDEX 01 00:03:37
"""


def test_cue_sheets_are_read():
    sheet = cue.parse(cue.decode(CUE.encode("utf-8")))
    assert (sheet.title, sheet.performer, sheet.date, sheet.genre, sheet.file) == ("Tones", "Joanna Newsom", "2006", "Art Pop", "Tones.wav")
    assert [(t.number, t.title, t.start) for t in sheet.tracks] == [(1, "Low", 0), (2, "Middle / Bridge", 150), (3, "High", 262)]
    assert sheet.tracks[0].isrc == "USDC10600001" and sheet.tracks[1].songwriter == "Someone Else"
    assert sheet.splittable()
    old = cue.decode('TITLE "Caf\xe9"\nFILE a.flac WAVE\n'.encode("cp1252"))
    assert cue.parse(old).title == "Café"
    assert cue.audio_for(sheet, ["Tones.flac", "cover.jpg"]) == "Tones.flac"  # converted since: same name
    assert cue.audio_for(sheet, ["Other.flac"]) is None
    per_track = cue.parse('FILE "01.flac" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\nFILE "02.flac" WAVE\nTRACK 02 AUDIO\nINDEX 01 00:00:00\n')
    assert not per_track.splittable()  # already one file per track


def tone_album(folder, bits=16, rate=44100, ext=".flac"):
    """Three tones (2 s, 1.5 s, 1.2 s) in one file, plus the cue sheet."""
    folder.mkdir(parents=True)
    fmt = {16: "s16", 24: "s32"}[bits]
    codec = ["-c:a", "flac", "-sample_fmt", fmt] + (["-bits_per_raw_sample", "24"] if bits == 24 else [])
    if ext == ".mp3":
        codec = ["-c:a", "libmp3lame", "-b:a", "192k"]
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=220:duration=2:sample_rate={rate}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration=1.5:sample_rate={rate}",
                    "-f", "lavfi", "-i", f"sine=frequency=880:duration=1.2:sample_rate={rate}",
                    "-filter_complex", "[0][1][2]concat=n=3:v=0:a=1", *codec, str(folder / f"Tones{ext}")], check=True)
    (folder / "Tones.cue").write_text(CUE.replace("00:03:37", "00:03:37"), encoding="utf-8")


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False))) as c:
        c.music = tmp_path / "music"
        yield c


@needs_ffmpeg
def test_split_a_flac_album_exactly_and_undo(client):
    c, album = client, client.music / "Joanna Newsom" / "Tones"
    tone_album(album)
    total = FLAC(album / "Tones.flac").info.total_samples
    found = c.get("/api/cue", params={"folder": "Joanna Newsom/Tones"}).json()
    [a] = found["albums"]
    assert a["audio"] == "Tones.flac" and a["can_split"] and a["result"] == "FLAC"
    assert [round(t["length"], 2) for t in a["tracks"]] == [2.0, 1.49, 1.2]

    res = c.post("/api/cue/split", json={"folder": "Joanna Newsom/Tones", "cue": "Tones.cue"}).json()
    assert res["failed"] == 0 and res["tracks"] == ["Joanna Newsom/Tones/01 Low.flac", "Joanna Newsom/Tones/02 Middle _ Bridge.flac",
                                                    "Joanna Newsom/Tones/03 High.flac"]
    names = sorted(p.name for p in album.iterdir())
    assert names == ["01 Low.flac", "02 Middle _ Bridge.flac", "03 High.flac"]  # the big file and cue: in Recently deleted
    samples = [FLAC(album / n).info.total_samples for n in names]
    assert samples == [150 * 588, 262 * 588 - 150 * 588, total - 262 * 588]  # 588 samples per CD frame at 44.1 kHz
    assert sum(samples) == total  # not one sample lost or doubled
    tags = FLAC(album / "02 Middle _ Bridge.flac")
    assert tags["title"] == ["Middle / Bridge"] and tags["tracknumber"] == ["2/3"] and tags["album"] == ["Tones"]
    assert tags["artist"] == ["Joanna Newsom"] and tags["composer"] == ["Someone Else"] and tags["date"] == ["2006"]
    assert FLAC(album / "01 Low.flac")["isrc"] == ["USDC10600001"] and tags["genre"] == ["Art Pop"]

    entry = c.get("/api/activity").json()[0]
    assert entry["kind"] == "split" and entry["can_undo"]
    assert c.get("/api/cue", params={"folder": "Joanna Newsom/Tones"}).json()["albums"] == []
    c.post(f"/api/activity/{entry['id']}/undo")
    assert sorted(p.name for p in album.iterdir()) == ["Tones.cue", "Tones.flac"]
    assert FLAC(album / "Tones.flac").info.total_samples == total


@needs_ffmpeg
def test_a_24_bit_album_stays_24_bit(client):
    album = client.music / "Hi-Res"
    tone_album(album, bits=24, rate=96000)
    assert client.post("/api/cue/split", json={"folder": "Hi-Res", "cue": "Tones.cue"}).json()["failed"] == 0
    info = FLAC(album / "01 Low.flac").info
    assert (info.bits_per_sample, info.sample_rate, info.total_samples) == (24, 96000, 2 * 96000)


@needs_ffmpeg
def test_mp3_is_cut_without_re_encoding(client):
    album = client.music / "Lossy"
    tone_album(album, ext=".mp3")
    [a] = client.get("/api/cue", params={"folder": "Lossy"}).json()["albums"]
    assert not a["lossless"] and a["result"] == "MP3"
    res = client.post("/api/cue/split", json={"folder": "Lossy", "cue": "Tones.cue"}).json()
    assert res["failed"] == 0 and all(t.endswith(".mp3") for t in res["tracks"])


@needs_ffmpeg
def test_split_refuses_clashes_and_strangers(client):
    album = client.music / "A"
    tone_album(album)
    (album / "01 Low.flac").write_bytes(b"mine")
    assert client.post("/api/cue/split", json={"folder": "A", "cue": "Tones.cue"}).status_code == 409
    assert (album / "Tones.flac").exists() and (album / "01 Low.flac").read_bytes() == b"mine"
    assert client.post("/api/cue/split", json={"folder": "A", "cue": "Nope.cue"}).status_code == 404
    assert client.post("/api/cue/split", json={"folder": "../x", "cue": "Tones.cue"}).status_code in (400, 403, 404, 422)
    assert client.get("/api/cue", params={"folder": "@deleted"}).status_code == 422
    # nothing staged was left behind:
    assert not list((client.music.parent / "config").rglob("*.flac"))


def test_library_health_points_out_cue_albums(tmp_path):
    from codetta.core.health import folder_has_cue, run

    (tmp_path / "A").mkdir()
    (tmp_path / "A" / "album.cue").write_text("FILE x WAVE")
    (tmp_path / "B").mkdir()
    track = lambda album, seconds: {"tags": {"album": album, "artist": "X", "title": "t", "tracknumber": "1"}, "duration": seconds}
    out = run([("A/album.flac", track("A", 3600)), ("B/album.flac", track("B", 3600)), ("C/01.flac", track("C", 200))],
              lambda folder: True, has_cue=folder_has_cue(lambda f: tmp_path / f))
    assert [(i["check"], i["folder"]) for i in out["issues"] if i["check"] == "cue_album"] == [("cue_album", "A")]
