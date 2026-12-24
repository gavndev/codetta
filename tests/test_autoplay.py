"""Autoplay: which source answers, how answers become library files, and variety."""

import random
import time

from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: F401 (fixture)

from codetta.core.audiomuse import AudioMuse, AudioMuseClient, AudioMuseError, AudioMuseStore
from codetta.core.autoplay import Autoplay

A1 = "11111111-1111-4111-8111-111111111111"  # the playing artist
A2 = "22222222-2222-4222-8222-222222222222"  # a similar artist
R2 = "33333333-3333-4333-8333-333333333333"  # one of A2's recordings


def lib():
    """{path: tags}: a small library of four artists."""
    out = {}
    for artist, mbid, genre in (("Juno Park", A1, "Indie Pop"), ("Mira Sol", A2, "Indie Pop"),
                                ("Ines Calder", "", "Ambient"), ("Theo Lindqvist", "", "Indie Pop")):
        for album in ("One", "Two"):
            for n in range(1, 5):
                tags = {"title": [f"{artist} {album} {n}"], "artist": [artist], "albumartist": [artist],
                        "album": [album], "genre": [genre]}
                if mbid:
                    tags["musicbrainz_artistid"] = [mbid]
                out[f"{artist}/{album}/{n:02}.flac"] = tags
    out["Mira Sol/One/01.flac"]["musicbrainz_trackid"] = [R2]
    return out


class FakeIndex:
    def __init__(self, tracks):
        self.tracks = tracks

    def paths_where(self, key, value, limit=5000):
        v = value.casefold()
        return {p for p, t in self.tracks.items() if any(x.casefold() == v for x in t.get(key, []))}

    def random_paths(self, n):
        return sorted(self.tracks)[:n]


def make(on=(), fetch=None, audiomuse=None, tracks=None):
    tracks = tracks or lib()
    return Autoplay(FakeIndex(tracks), lambda ps: {p: tracks[p] for p in ps if p in tracks}, lambda cid: cid in on,
                    fetch or (lambda url: (_ for _ in ()).throw(AssertionError(f"no network expected: {url}"))),
                    audiomuse, rnd=random.Random(1))


SEED = "Juno Park/One/01.flac"


def artist_of(p):
    return p.split("/")[0]


def test_with_every_connection_off_the_library_keeps_playing():
    r = make().next_tracks([SEED], n=6)
    assert r["source"] == "library" and r["because"] == "Juno Park"
    assert len(r["paths"]) == 6 and SEED not in r["paths"]


def test_variety_no_repeats_two_per_artist_and_never_the_same_album_twice_in_a_row():
    r = make().next_tracks([SEED], avoid={"Juno Park/Two/01.flac"}, n=6)
    paths = r["paths"]
    assert len(paths) == 6 and len(set(paths)) == 6 and "Juno Park/Two/01.flac" not in paths
    counts = {}
    for p in paths:
        counts[artist_of(p)] = counts.get(artist_of(p), 0) + 1
    assert max(counts.values()) <= 2
    assert all(a.rsplit("/", 1)[0] != b.rsplit("/", 1)[0] for a, b in zip(paths, paths[1:], strict=False))
    assert all(artist_of(a) != artist_of(b) for a, b in zip(paths, paths[1:], strict=False))  # nobody twice in a row


def test_more_of_the_same_people_beats_something_unrelated():
    r = make().next_tracks([SEED], n=12)  # three Indie Pop artists, and Ines Calder's Ambient
    assert len(r["paths"]) == 12 and not any(artist_of(p) == "Ines Calder" for p in r["paths"])


class FakeAudioMuse:
    def __init__(self, answer=None, error=None):
        self.answer, self.error = answer or [], error
        self.store = type("S", (), {"configured": True})()
        self.asked = []

    def similar(self, title, artist, n=30):
        self.asked.append((title, artist))
        if self.error:
            raise self.error
        return self.answer


def test_audiomuse_only_adds_to_songs_that_fit():
    """Sounding alike is a bonus: it lifts a song that fits, and can't put one that doesn't in front."""
    am = FakeAudioMuse([{"title": "Ines Calder One 1", "artist": "Ines Calder", "album": "One"},
                        {"title": "Theo Lindqvist Two 3", "artist": "Theo Lindqvist", "album": ""},
                        {"title": "Not In The Library", "artist": "Nobody", "album": ""}])
    firsts = {"Ines Calder": 0, "Theo": 0}
    for seed in range(20):
        ap = make(on={"audiomuse"}, audiomuse=am)
        ap.rnd = random.Random(seed)
        r = ap.next_tracks([SEED], n=6)
        assert am.asked[0] == ("Juno Park One 1", "Juno Park")
        assert "Theo Lindqvist/Two/03.flac" in r["paths"]  # same genre, and it sounds alike
        assert artist_of(r["paths"][0]) == "Juno Park"  # the playing artist still leads
        assert r["paths"].index("Theo Lindqvist/Two/03.flac") < 4
        firsts["Ines Calder"] += "Ines Calder/One/01.flac" in r["paths"][:4]
    assert firsts["Ines Calder"] == 0  # another genre: sounding alike isn't enough to lead
    assert r["source"] == "audiomuse"


def test_a_failing_source_falls_through_quietly():
    am = FakeAudioMuse(error=AudioMuseError("Couldn't reach AudioMuse-AI"))
    r = make(on={"audiomuse"}, audiomuse=am).next_tracks([SEED], n=5)
    assert r["source"] == "library" and len(r["paths"]) == 5


def test_listenbrainz_similar_artists_by_id_then_by_name():
    asked = []

    def fetch(url):
        asked.append(url)
        return [{"artist_mbid": A1, "name": "Juno Park"},  # itself: skipped
                {"artist_mbid": "66666666-6666-4666-8666-666666666666", "name": "Not In The Library"},
                {"artist_mbid": A2, "name": "Renamed Since"},  # found by its ID, whatever the tags call it
                {"artist_mbid": "44444444-4444-4444-8444-444444444444", "name": "Ines Calder"}]

    ap = make(on={"listenbrainz"}, fetch=fetch)
    r = ap.next_tracks([SEED], n=8)
    assert r["source"] == "listenbrainz"
    assert asked and asked[0].startswith("https://labs.api.listenbrainz.org/similar-artists/json?") and asked[0].endswith(A1)
    assert any(artist_of(p) == "Mira Sol" for p in r["paths"])
    assert any(artist_of(p) == "Ines Calder" for p in r["paths"])  # by name (no IDs in those tags), another genre
    assert any(artist_of(p) == "Juno Park" for p in r["paths"])  # and the playing artist's own songs
    ap.next_tracks([SEED], n=8)
    assert len(asked) == 1  # the second time came from memory


def test_listenbrainz_needs_a_musicbrainz_artist_id():
    seed = "Ines Calder/One/01.flac"  # no MusicBrainz IDs
    r = make(on={"listenbrainz"}).next_tracks([seed], n=3)  # fetch would fail the test if called
    assert r["source"] == "library"


def test_deezer_too_busy_for_related_artists_is_asked_again():
    """Deezer's "quota exceeded" comes as an ordinary answer. It was remembered as "no related artists"."""
    busy = [True]

    def fetch(url):
        if "/search/artist" in url:
            return {"data": [{"id": 7, "name": "Juno Park", "nb_fan": 90000}]}
        return {"error": {"code": 4, "message": "Quota limit exceeded"}} if busy[0] else {"data": [{"id": 8, "name": "Ines Calder"}]}

    ap = make(on={"deezer"}, fetch=fetch)
    assert "Ines Calder" not in {artist_of(p) for p in ap.next_tracks([SEED], n=4)["paths"]}
    busy[0] = False
    assert "Ines Calder" in {artist_of(p) for p in ap.next_tracks([SEED], n=4)["paths"]}


def test_deezer_related_artists_by_name_and_answers_are_remembered():
    asked = []

    def fetch(url):
        asked.append(url)
        if "/search/artist" in url:  # a namesake with few fans comes first
            return {"data": [{"id": 6, "name": "Juno Park", "nb_fan": 40}, {"id": 7, "name": "Juno Park", "nb_fan": 90000}]}
        assert "/artist/7/related" in url
        return {"data": [{"id": 8, "name": "Ines Calder"}, {"id": 9, "name": "Nobody Here"}]}

    ap = make(on={"deezer"}, fetch=fetch)
    r = ap.next_tracks([SEED], n=4)
    assert r["source"] == "deezer"
    assert {artist_of(p) for p in r["paths"]} == {"Juno Park", "Ines Calder"}
    ap.next_tracks([SEED], n=4)
    assert len(asked) == 2  # the second time came from memory


def test_an_artist_both_sources_name_counts_for_more():
    def fetch(url):
        if "listenbrainz" in url:
            return [{"artist_mbid": "44444444-4444-4444-8444-444444444444", "name": "Theo Lindqvist"},
                    {"artist_mbid": A2, "name": "Mira Sol"}]
        if "/search/artist" in url:
            return {"data": [{"id": 7, "name": "Juno Park", "nb_fan": 90000}]}
        return {"data": [{"id": 8, "name": "Mira Sol"}, {"id": 9, "name": "Ines Calder"}]}

    tracks = lib()
    for t in tracks.values():
        t.pop("genre")  # nothing but the sources to go on
    juno = {p for p in tracks if p.startswith("Juno")}
    ap = make(on={"deezer", "listenbrainz"}, fetch=fetch, tracks=tracks)
    scores = {}
    for seed in range(30):  # Theo Lindqvist is ListenBrainz's first choice; Mira Sol is Deezer's, and both name her
        ap.rnd = random.Random(seed)
        first = artist_of(ap.next_tracks([SEED], avoid=juno, n=1)["paths"][0])
        scores[first] = scores.get(first, 0) + 1
    assert scores.get("Mira Sol", 0) >= 27


def test_no_seeds_still_plays_something():
    r = make(on={"audiomuse", "listenbrainz", "deezer"}).next_tracks([], n=3)
    assert r["source"] == "library" and len(r["paths"]) == 3


# --- What fits: the people on the track, the era, the genres, what you play together ------------

def song(artist, title, year, genres, artists=None, album=None):
    return {"title": [title], "artist": [artist], "albumartist": [(artists or [artist])[0]], "artists": artists or [artist],
            "album": [album or f"{title} album"], "originaldate": [f"{year}-01-01"], "genre": genres}


def rnb():
    """A library where the old way went wrong: plenty of hip hop from every year."""
    t = {
        "seed": song("Brena feat. Yeo", "Talk", 2004, ["R&B", "Soul", "Hip-Hop"], ["Brena", "Yeo"]),
        "brena-1": song("Brena", "Full Moon", 2002, ["R&B", "Soul"]),
        "brena-2": song("Brena", "Afro", 2004, ["R&B"]),
        "yeo-old": song("Yeo", "Dropout", 2004, ["Hip-Hop"]),
        "yeo-new": song("Yeo", "Vultures", 2024, ["Hip-Hop"]),
        "guest": song("Fab feat. Yeo", "Guest Spot", 2005, ["Hip-Hop"], ["Fab", "Yeo"]),  # on someone else's album
        "era-1": song("Jamie F", "Unpredictable", 2005, ["R&B", "Soul"]),
        "era-2": song("T-Payne", "Rappa", 2005, ["R&B", "Hip-Hop"]),
        "late-1": song("Newer One", "Streaming", 2023, ["R&B", "Soul"]),
        "late-2": song("Newer Two", "Viral", 2022, ["R&B", "Hip-Hop"]),
    }
    for n in range(30):  # the bulk of the library: hip hop from another time
        t[f"filler-{n:02}"] = song(f"Rapper {n}", f"Banger {n}", 2019 + n % 5, ["Hip-Hop"])
    return t


def test_a_feature_leads_to_everyone_on_the_track_and_the_songs_they_appear_on():
    r = make(tracks=rnb()).next_tracks(["seed"], n=6)
    assert {"brena-1", "brena-2"} & set(r["paths"][:3])  # the playing artist first
    assert "yeo-old" in r["paths"] and "guest" in r["paths"]  # the featured artist's own song, and one they guest on
    assert r["because"] == "Brena feat. Yeo" and r["source"] == "library"


def test_songs_from_the_same_years_come_before_ones_from_decades_away():
    for seed in range(20):
        ap = make(tracks=rnb())
        ap.rnd = random.Random(seed)
        paths = ap.next_tracks(["seed"], n=8)["paths"]
        assert "era-1" in paths and "era-2" in paths  # R&B from 2005
        for late in ("late-1", "late-2"):  # R&B too, but twenty years on
            assert late not in paths or paths.index(late) > max(paths.index("era-1"), paths.index("era-2"))
        if "yeo-new" in paths:  # the featured artist's new songs: still theirs, but after their old ones
            assert paths.index("yeo-new") > paths.index("yeo-old")
        assert sum(p.startswith("filler") for p in paths) <= 1  # "it's hip hop too" isn't enough


def test_a_remaster_counts_as_the_year_the_song_came_out():
    tracks = rnb()
    tracks["era-1"]["date"] = ["2021-06-01"]  # a reissue: originaldate still says 2005
    tracks["late-1"]["date"] = ["2004-01-01"]
    paths = make(tracks=tracks).next_tracks(["seed"], n=8)["paths"]
    assert "era-1" in paths and (("late-1" not in paths) or paths.index("late-1") > paths.index("era-1"))


def test_artists_are_taken_apart_only_into_artists_the_library_has():
    tracks = {
        "seed": {"title": ["Hug"], "artist": ["Dray"], "albumartist": ["Party Next & Dray"], "album": ["Songs"], "genre": ["A"]},
        "party": {"title": ["Recognise"], "artist": ["Party Next"], "albumartist": ["Party Next"], "album": ["Two"], "genre": ["B"]},
        "dray": {"title": ["Good"], "artist": ["Dray feat. Rhi"], "albumartist": ["Dray"], "album": ["Views"], "genre": ["B"]},
        "fire": {"title": ["September"], "artist": ["Earth, Wind & Fire"], "albumartist": ["Earth, Wind & Fire"], "album": ["Best"], "genre": ["C"]},
        "earth": {"title": ["Dirt"], "artist": ["Earth"], "albumartist": ["Earth"], "album": ["Soil"], "genre": ["D"]},
        "wind": {"title": ["Gust"], "artist": ["Somebody"], "albumartist": ["Somebody"], "album": ["Air"], "genre": ["E"]},
    }
    ap = make(tracks=tracks)
    assert [n for n, _ in ap._people(tracks["seed"])] == ["Dray", "Party Next"]
    assert set(ap.next_tracks(["seed"], n=2)["paths"]) == {"party", "dray"}
    assert [n for n, _ in ap._people(tracks["fire"])] == ["Earth, Wind & Fire", "Earth"]  # "Wind" and "Fire" aren't artists here


def test_songs_you_play_together_get_a_lift():
    tracks = rnb()
    hour = 3600.0
    plays = []
    for day in range(3):  # three evenings: the seed, then the same filler song
        plays += [("seed", day * 24 * hour), ("filler-07", day * 24 * hour + 240), ("filler-08", day * 24 * hour + 3 * hour)]
    plays.append(("filler-09", 240.0))  # once, by chance
    asked = []

    def history():
        asked.append(1)
        return sorted(plays, key=lambda x: x[1])

    ap = make(tracks=tracks)
    assert ap._together("seed", history()) == {"filler-07": 0.3}
    with_history, without = 0, 0
    for seed in range(20):
        ap.rnd = random.Random(seed)
        with_history += "filler-07" in ap.next_tracks(["seed"], n=8, history=history)["paths"]
        ap.rnd = random.Random(seed)
        without += "filler-07" in ap.next_tracks(["seed"], n=8)["paths"]
    assert with_history > without and with_history >= 15


def test_interludes_and_skits_wait_for_their_album():
    tracks = rnb()
    tracks["skit"] = song("Brena", "Phone Call (Skit)", 2004, ["R&B", "Soul"])
    tracks["interlude"] = song("Jamie F", "Intuition Interlude", 2005, ["R&B", "Soul"])
    for seed in range(10):
        ap = make(tracks=tracks)
        ap.rnd = random.Random(seed)
        assert not {"skit", "interlude"} & set(ap.next_tracks(["seed"], n=6)["paths"])


def test_one_version_of_a_song_and_not_the_instrumental():
    tracks = rnb()
    for n, extra in enumerate(("", " (sped up)", " (instrumental)", " [Slowed + Reverb]")):
        tracks[f"heart-{n}"] = song("Jamie F", "Heart of a Woman" + extra, 2005, ["R&B", "Soul"], album=f"Heart {n}")
    for seed in range(10):
        ap = make(tracks=tracks)
        ap.rnd = random.Random(seed)
        paths = ap.next_tracks(["seed"], n=10)["paths"]
        assert [p for p in paths if p.startswith("heart")] in ([], ["heart-0"])


def test_a_very_big_pool_is_never_padded_with_songs_that_dont_fit():
    tracks = rnb()
    for n in range(40):
        tracks[f"other-{n:02}"] = song(f"Fiddler {n}", f"Reel {n}", 1975, ["Folk"])  # nothing in common
    paths = make(tracks=tracks).next_tracks(["seed"], n=500, fill=False)["paths"]
    assert 9 <= len(paths) < len(tracks) and not any(p.startswith("other") for p in paths)
    assert len(make(tracks=tracks).next_tracks(["seed"], n=60)["paths"]) == 60  # asked to fill: the music goes on


def test_a_big_batch_for_a_music_app_stays_on_topic():
    """A music app asks for 30 at once: more per artist, rather than filling up with anything."""
    paths = make(tracks=rnb()).next_tracks(["seed"], n=30)["paths"]
    assert len(paths) == 30
    assert all(not p.startswith("filler") for p in paths[:9])


# --- AudioMuse-AI client ------------------------------------------------------------------------

def test_audiomuse_client_sends_the_token_and_reads_similar_tracks():
    seen = {}

    def request(method, url, headers, body):
        seen.update(method=method, url=url, headers=headers)
        return 200, b'[{"item_id": "x", "title": "Coastline", "author": "Mira Sol", "album": "unknown", "distance": 0.1}]'

    out = AudioMuseClient("audiomuse:8000/", "secret-token", request).similar("Harbour Song", "Oda Saar", 5)
    assert out == [{"title": "Coastline", "artist": "Mira Sol", "album": ""}]
    assert seen["url"].startswith("http://audiomuse:8000/api/similar_tracks?title=Harbour+Song&artist=Oda+Saar&n=5")
    assert seen["headers"]["Authorization"] == "Bearer secret-token"


def test_audiomuse_turned_down_token_reads_plainly(tmp_path):
    store = AudioMuseStore(tmp_path / "audiomuse.json")
    store.settings.url = "http://audiomuse:8000"
    am = AudioMuse(store, lambda: True, request=lambda *a: (401, b'{"error": "Unauthorized"}'))
    am.check()
    assert "turned down the token" in am.last_error


def test_audiomuse_settings_file_is_private(tmp_path):
    store = AudioMuseStore(tmp_path / "audiomuse.json")
    store.settings.url, store.settings.token = "http://am:8000", "t0ken"
    store.save()
    assert (tmp_path / "audiomuse.json").stat().st_mode & 0o077 == 0
    again = AudioMuseStore(tmp_path / "audiomuse.json")
    assert again.url == "http://am:8000" and again.token == "t0ken"


# --- The route ----------------------------------------------------------------------------------

def test_route_plays_on_from_the_library_and_ignores_paths_outside_it(album_dir, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient

    from codetta.web.app import Settings, create_app
    app = create_app(Settings(music_dir=album_dir, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        for _ in range(100):  # the index scans in the background: wait for it
            if c.get("/api/search?q=opening").json().get("tracks"):
                break
            time.sleep(0.05)
        r = c.post("/api/autoplay/next", json={"seeds": ["../../etc/passwd", "Coda Tester/Fixture Album/01.flac"],
                                               "avoid": ["Coda Tester/Fixture Album/02.mp3"], "n": 5}).json()
    paths = [t["path"] for t in r["tracks"]]
    assert r["source"] == "library" and r["source_name"] == "your library"
    assert paths == ["Coda Tester/Fixture Album/03.m4a"]


# --- Modes: one way of picking at a time ------------------------------------------------------------


def test_same_artist_mode_plays_only_that_artist_while_there_is_more():
    """Nothing but the playing artist (one album may follow itself), nothing online, and when their
    songs run out the mix carries on so the music doesn't stop."""
    ap = make(on={"listenbrainz", "deezer"})  # on, and never asked: make() fails on any request
    r = ap.next_tracks([SEED], n=5, mode="artist")
    assert r["mode"] == "artist" and r["source"] == "library" and len(r["paths"]) == 5
    assert {artist_of(p) for p in r["paths"]} == {"Juno Park"}
    more = make().next_tracks([SEED], n=10, mode="artist")  # only seven others by Juno Park
    assert [artist_of(p) for p in more["paths"][:7]] == ["Juno Park"] * 7 and len(more["paths"]) == 10
    assert all(artist_of(p) != "Juno Park" for p in more["paths"][7:])
    assert more["mode"] == "artist"  # most of them are
    # Everything of theirs already played or queued: it's the mix that picks, and the answer says so.
    gone = make().next_tracks([SEED], avoid={p for p in lib() if artist_of(p) == "Juno Park"}, n=6, mode="artist")
    assert gone["mode"] == "mix" and len(gone["paths"]) == 6 and "Juno Park" not in {artist_of(p) for p in gone["paths"]}
    short = make().next_tracks([SEED], n=10, mode="artist", fill=False)
    assert len(short["paths"]) == 7  # an app that wants only what fits gets only that


def test_same_genre_mode_stays_in_the_genre():
    r = make().next_tracks([SEED], n=10, mode="genre")
    assert r["mode"] == "genre" and len(r["paths"]) == 10
    assert "Ines Calder" not in {artist_of(p) for p in r["paths"]}  # Ambient, not Indie Pop
    assert len({artist_of(p) for p in r["paths"]}) == 3  # across the genre, not one artist


def test_audiomuse_mode_plays_what_audiomuse_says_in_its_order():
    am = FakeAudioMuse([{"title": "Ines Calder One 1", "artist": "Ines Calder", "album": "One"},
                        {"title": "Theo Lindqvist Two 3", "artist": "Theo Lindqvist", "album": ""},
                        {"title": "Not In The Library", "artist": "Nobody", "album": ""}])
    am.ready = True
    r = make(on={"audiomuse"}, audiomuse=am).next_tracks([SEED], n=2, mode="audiomuse")
    assert r["paths"] == ["Ines Calder/One/01.flac", "Theo Lindqvist/Two/03.flac"]  # another genre is fine: it sounds alike
    assert r["mode"] == "audiomuse" and r["source"] == "audiomuse"
    topped = make(on={"audiomuse"}, audiomuse=am).next_tracks([SEED], n=6, mode="audiomuse")
    assert topped["paths"][:2] == r["paths"] and len(topped["paths"]) == 6  # two is all it had: the mix goes on
    # Not connected (or switched off since it was chosen): it's the mix, and says so.
    am.ready = False
    off = make(audiomuse=am).next_tracks([SEED], n=4, mode="audiomuse")
    assert off["mode"] == "mix" and len(off["paths"]) == 4
    assert make().next_tracks([SEED], n=4, mode="nonsense")["mode"] == "mix"


def test_a_genre_spelled_another_way_is_the_same_genre():
    """"Hip-Hop" and "Hip Hop" are one genre: Autoplay's genre mode finds both, and they count as shared."""
    tracks = {
        "a/1.flac": {"artist": ["A"], "title": ["One"], "genre": ["Hip-Hop"], "date": ["2004"]},
        "b/1.flac": {"artist": ["B"], "title": ["Two"], "genre": ["Hip Hop"], "date": ["2005"]},
        "c/1.flac": {"artist": ["C"], "title": ["Three"], "genre": ["hiphop; Soul"], "date": ["2003"]},
        "d/1.flac": {"artist": ["D"], "title": ["Four"], "genre": ["Country"], "date": ["2004"]},
    }

    class Spelled(FakeIndex):
        def distinct_values(self, key):
            return sorted({x.casefold() for t in self.tracks.values() for x in t.get(key, [])})

        def paths_where(self, key, value, limit=5000):
            v = value.casefold()
            return {p for p, t in self.tracks.items() if any(x.casefold() == v for x in t.get(key, []))}

    auto = Autoplay(Spelled(tracks), lambda ps: {p: tracks[p] for p in ps if p in tracks}, lambda cid: False,
                    lambda url: (_ for _ in ()).throw(AssertionError(url)), None, rnd=random.Random(1))
    got = auto.next_tracks(["a/1.flac"], n=3, mode="genre", fill=False)["paths"]
    assert set(got) == {"b/1.flac", "c/1.flac"}
