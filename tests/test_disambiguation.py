"""MusicBrainz's disambiguation ("Deluxe edition", "UK band") written on a match and usable in
names, and the "Move feat. to the title" action (discussion #31)."""

import shutil

import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4

from codetta.core.engine import MetadataEngine
from codetta.core.musicbrainz import album_tags, release_tracks, track_tags
from codetta.core.organize import Source, render
from codetta.plugins.builtin.tidy import _feat_to_title
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import ARTIST, release, track


def test_a_match_writes_the_release_and_artist_disambiguation():
    rel = release(tracks=[track(1, "One")], disambiguation="Deluxe edition",
                  **{"artist-credit": [{"name": "Genesis", "joinphrase": "",
                                        "artist": {**ARTIST, "name": "Genesis", "disambiguation": "UK band"}}]})
    tags = album_tags(rel)
    assert tags["musicbrainz_albumcomment"] == ["Deluxe edition"]
    assert tags["musicbrainz_albumartistcomment"] == ["UK band"]


def test_no_disambiguation_writes_nothing():
    rel = release(tracks=[track(1, "One")])
    t = track_tags(rel, release_tracks(rel)[0])
    assert "musicbrainz_albumcomment" not in t and "musicbrainz_albumartistcomment" not in t


@pytest.mark.parametrize("name,check", [
    ("sample.flac", lambda p: FLAC(p)["musicbrainz_albumcomment"] == ["Deluxe edition"]),
    ("sample.mp3", lambda p: ID3(p)["TXXX:MusicBrainz Album Comment"].text == ["Deluxe edition"]),
    ("sample.m4a", lambda p: MP4(p)["----:com.apple.iTunes:MusicBrainz Album Comment"] == [b"Deluxe edition"]),
])
def test_stored_where_beets_and_navidrome_read_it(fixture_copy, name, check):
    path = fixture_copy(name)
    e = MetadataEngine()
    e.update_tags(path, {"musicbrainz_albumcomment": "Deluxe edition", "musicbrainz_albumartistcomment": "UK band"})
    assert check(path)
    tags = e.load_metadata(path).tags
    assert tags["musicbrainz_albumcomment"] == ["Deluxe edition"]
    assert tags["musicbrainz_albumartistcomment"] == ["UK band"]


def test_organize_names_use_the_disambiguation():
    s = Source("In/x.flac", {"albumartist": ["Genesis"], "album": ["Live"], "title": ["Song"], "tracknumber": ["1"],
                             "musicbrainz_albumcomment": ["Deluxe edition"],
                             "musicbrainz_albumartistcomment": ["UK band"]}, "flac")
    pattern = "{albumartist}[ ({albumartistcomment})]/{album}[ ({albumversion})]/{track} {title}"
    assert render(pattern, s) == "Genesis (UK band)/Live (Deluxe edition)/01 Song.flac"
    assert render("{albumartist}[ ({albumartistdisambig})]/{album}[ ({albumdisambig})]/{title}", s) == \
        "Genesis (UK band)/Live (Deluxe edition)/Song.flac"
    plain = Source("In/x.flac", {"albumartist": ["Genesis"], "album": ["Live"], "title": ["Song"]}, "flac")
    assert render(pattern, plain) == "Genesis/Live/Song.flac"


@pytest.mark.parametrize("title,artist,want", [
    ("B€NZ (Bessey remix)", "Mau P feat. Bessey & Syaqish",
     {"artist": ["Mau P"], "title": ["B€NZ (Bessey remix) (feat. Bessey & Syaqish)"]}),
    ("X", "A (ft. B)", {"artist": ["A"], "title": ["X (feat. B)"]}),
    ("X", "A [Featuring B, C]", {"artist": ["A"], "title": ["X (feat. B, C)"]}),
    ("X", "Little Feat feat. Guest", {"artist": ["Little Feat"], "title": ["X (feat. Guest)"]}),
    ("X", "Little Feat", None),            # a band's own name
    ("X", "&Friends, Ch. & Brent Faiyaz", None),  # a shared credit, not a guest
    ("X feat. B", "A feat. B", None),      # the title already names its guests
    ("", "A feat. B", None),               # no title to move them to
])
def test_feat_to_title(title, artist, want):
    assert _feat_to_title({"title": [title], "artist": [artist]}) == want


def test_feat_to_title_action_previews_applies_and_undoes(tmp_path):
    music = tmp_path / "music" / "Album"
    music.mkdir(parents=True)
    f = music / "01.flac"
    shutil.copy2(FIXTURES_DIR / "sample.flac", f)
    MetadataEngine().update_tags(f, {"title": "Song", "artist": "Main feat. Guest", "artists": ["Main", "Guest"]})
    before = MetadataEngine().load_metadata(f).tags
    c = TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False)))
    assert "tidy.feat-to-title" in {a["id"] for a in c.get("/api/plugins").json()["actions"]}
    prev = c.post("/api/actions/tidy.feat-to-title/run", json={"folder": "Album"}).json()
    assert prev["changing"] == 1
    assert c.post("/api/actions/tidy.feat-to-title/run", json={"folder": "Album", "dry_run": False}).status_code == 200
    tags = c.get("/api/track", params={"path": "Album/01.flac"}).json()["tags"]
    assert tags["title"] == ["Song (feat. Guest)"] and tags["artist"] == ["Main"]
    assert tags["artists"] == ["Main", "Guest"]  # the full credit list stays
    entry = c.get("/api/activity").json()[0]
    assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    assert MetadataEngine().load_metadata(f).tags == before
