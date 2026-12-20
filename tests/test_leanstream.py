"""The player's stream leaves a big embedded picture out, so the sound starts sooner (core/leanstream.py)."""

import io
import os
import shutil

import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from PIL import Image

from codetta.core.engine import MetadataEngine
from codetta.core.leanstream import lean
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR


def big_picture() -> bytes:
    img = Image.frombytes("RGB", (700, 700), os.urandom(700 * 700 * 3))  # noise: it can't be made small
    buf = io.BytesIO()
    img.save(buf, "PNG")
    assert len(buf.getvalue()) > 1_000_000
    return buf.getvalue()


@pytest.fixture
def client(tmp_path):
    music = tmp_path / "music" / "A"
    music.mkdir(parents=True)
    e = MetadataEngine()
    pic = big_picture()
    for name in ("big.flac", "big.mp3", "small.flac"):
        shutil.copy2(FIXTURES_DIR / f"sample.{name.split('.')[1]}", music / name)
    e.update_artwork(music / "big.flac", pic)
    e.update_artwork(music / "big.mp3", pic)
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False))) as c:
        c.music = music
        yield c


def test_a_flac_streams_without_its_picture_and_every_audio_byte(client, tmp_path):
    whole = (client.music / "big.flac").read_bytes()
    res = client.get("/api/stream", params={"path": "A/big.flac"})
    assert res.status_code == 200 and res.headers["accept-ranges"] == "bytes"
    out = res.content
    assert len(out) < len(whole) - 1_000_000 and int(res.headers["content-length"]) == len(out)
    (tmp_path / "lean.flac").write_bytes(out)
    lean_flac, orig = FLAC(tmp_path / "lean.flac"), FLAC(client.music / "big.flac")
    assert lean_flac.pictures == [] and orig.pictures  # the cover is left out of the stream only
    assert lean_flac.info.length == orig.info.length and lean_flac.info.md5_signature == orig.info.md5_signature
    assert dict(lean_flac.tags) == dict(orig.tags)  # the tags are still there
    audio = lean(client.music / "big.flac").skip
    assert out.endswith(whole[audio:])  # the sound itself, byte for byte


def test_ranges_seek_inside_the_lean_stream(client):
    full = client.get("/api/stream", params={"path": "A/big.flac"}).content
    for rng, want in (("bytes=0-99", full[:100]), ("bytes=40-5000", full[40:5001]), ("bytes=100-", full[100:]),
                      ("bytes=-50", full[-50:])):
        res = client.get("/api/stream", params={"path": "A/big.flac"}, headers={"Range": rng})
        assert res.status_code == 206 and res.content == want, rng
        assert res.headers["content-range"].endswith(f"/{len(full)}")
    assert client.get("/api/stream", params={"path": "A/big.flac"}, headers={"Range": f"bytes={len(full) + 5}-"}).status_code == 416


def test_an_mp3_starts_at_its_first_frame(client):
    whole = (client.music / "big.mp3").read_bytes()
    out = client.get("/api/stream", params={"path": "A/big.mp3"}).content
    assert len(out) < len(whole) - 1_000_000 and whole.endswith(out)
    assert out[0] == 0xFF and out[1] & 0xE0 == 0xE0  # an MPEG frame sync, not "ID3"


def test_a_file_without_a_big_picture_is_handed_out_as_it_is(client):
    whole = (client.music / "small.flac").read_bytes()
    assert lean(client.music / "small.flac") is None
    assert client.get("/api/stream", params={"path": "A/small.flac"}).content == whole
