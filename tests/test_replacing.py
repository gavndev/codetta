"""Which songs are the same in two copies of an album, and which copy sounds better."""

from codetta.core.replacing import compare, pair_songs


def song(title, n, secs=200, disc=1, **more):
    return {"tags": {"title": [title], "tracknumber": [str(n)], "discnumber": [str(disc)]}, "duration": secs,
            "format": "mp3", "bitrate": 320_000, **more}


FLAC = {"format": "flac", "bits": 16, "sample_rate": 44100, "bitrate": 900_000}


def test_songs_pair_by_title_whatever_their_place():
    old = {"a": song("Come Together", 1), "b": song("Something", 2)}
    new = {"x": song("Something", 1), "y": song("COME TOGETHER!", 2)}
    assert pair_songs(old, new) == {"a": "y", "b": "x"}


def test_a_title_spelled_another_way_pairs_by_place_and_length():
    assert pair_songs({"a": song("Pt. 1", 3, 181)}, {"x": song("Part One", 3, 180)}) == {"a": "x"}
    assert pair_songs({"a": song("Pt. 1", 3, 181)}, {"x": song("Something else", 3, 240)}) == {}


def test_a_live_version_isnt_the_same_song():
    assert pair_songs({"a": song("One", 1, 200)}, {"x": song("One", 1, 420)}) == {}


def test_the_same_title_twice_pairs_with_the_nearest_place():
    old = {"a": song("Intro", 1, 30), "b": song("Intro", 1, 32, disc=2)}
    new = {"x": song("Intro", 1, 32, disc=2), "y": song("Intro", 1, 30)}
    assert pair_songs(old, new) == {"a": "y", "b": "x"}


def test_which_copy_sounds_better():
    mp3, low, flac = song("One", 1), song("One", 1, bitrate=128_000), song("One", 1, **FLAC)
    hires = song("One", 1, **{**FLAC, "bits": 24, "sample_rate": 96000})
    aac = song("One", 1, format="m4a", codec="mp4a.40.2", bitrate=256_000)
    assert compare([mp3], [flac]) == {"old": "MP3 320", "new": "FLAC", "verdict": "better"}
    assert compare([flac], [mp3])["verdict"] == "worse"
    assert compare([flac], [hires]) == {"old": "FLAC", "new": "Hi-Res FLAC", "verdict": "better"}
    assert compare([low], [mp3])["verdict"] == "better" and compare([mp3], [low])["verdict"] == "worse"
    assert compare([mp3], [mp3])["verdict"] == "same"
    assert compare([mp3], [aac])["verdict"] == "other"  # bitrates of two formats don't compare
    assert compare([flac, flac], [flac, mp3])["verdict"] == "worse"  # an album is as good as its worst song
    assert compare([], [flac]) is None
