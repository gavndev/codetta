"""Search as you type, and search results by how well they match (core/suggest.py, /api/search/suggest).

The library below is the one from the screenshot that asked for this: searching "lil baby" listed
"bank account" (Baby Keem feat. Lil Uzi Vert) first, because both words were somewhere in it."""

from codetta.core.subsonic import Catalog
from codetta.core.suggest import Suggester, credit_names, edits, match, near, norm, song_rank


def song(path, title, artist, album, albumartist=None, genre="Hip Hop"):
    tags = {"title": [title], "artist": [artist], "album": [album], "albumartist": [albumartist or artist], "genre": [genre]}
    return (path, 1, 1_700_000_000 * 10**9, {"path": path, "tags": tags})


ROWS = [
    song("Baby Keem/The Melodic Blue/10 bank account.flac", "bank account", "Baby Keem feat. Lil Uzi Vert", "The Melodic Blue"),
    song("DJ Khaled/Khaled Khaled/01 One of Them.flac", "One of Them", "DJ Khaled, Future & Lil Baby", "Khaled Khaled", "DJ Khaled"),
    song("Drake/Certified Lover Boy/03 Girls Want Girls.flac", "Girls Want Girls", "Drake & Lil Baby", "Certified Lover Boy", "Drake"),
    song("Lil Baby/Drip Too Hard/01 Drip Too Hard.flac", "Drip Too Hard", "Lil Baby & Gunna", "Drip Too Hard", "Lil Baby & Gunna"),
    song("Lil Baby/My Turn/01 Get Ugly.flac", "Get Ugly", "Lil Baby", "My Turn"),
    song("Lil Baby/My Turn/02 Heatin Up.flac", "Heatin Up", "Lil Baby feat. Gunna", "My Turn", "Lil Baby"),
    song("Lil Uzi Vert/Eternal Atake/01 Baby Pluto.flac", "Baby Pluto", "Lil Uzi Vert", "Eternal Atake"),
    song("A$AP Rocky/Testing/01 Distorted Records.flac", "Distorted Records", "A$AP Rocky", "Testing"),
    song("Simon & Garfunkel/Bookends/01 America.flac", "America", "Simon & Garfunkel", "Bookends", genre="Folk"),
    song("Beyoncé/Lemonade/01 Pray You Catch Me.flac", "Pray You Catch Me", "Beyoncé", "Lemonade", genre="R&B"),
]


def test_names_compare_without_case_accents_or_symbols():
    assert norm("A$AP Rocky") == "asap rocky" and norm("Simon & Garfunkel") == "simon and garfunkel"
    assert norm("Beyoncé") == "beyonce"


def test_a_whole_name_beats_its_start_beats_its_words():
    q = norm("lil baby")
    scores = [match(q, norm(n)) for n in ("Lil Baby", "Lil Baby & Gunna", "Baby Keem Lil Uzi Vert", "Lilly Babylon")]
    assert scores[0] == 1.0 and scores[0] > scores[1] > scores[3] > scores[2] > 0
    assert match(norm("lil bab"), norm("Lil Baby")) > 0.8  # still typing
    assert match(norm("beatles"), norm("The Beatles")) == 1.0
    assert match(norm("xyz"), norm("Lil Baby")) == 0


def test_every_name_in_a_credit_is_an_artist():
    assert credit_names("DJ Khaled, Future & Lil Baby")[:3] == ["DJ Khaled", "Future", "Lil Baby"]
    assert credit_names("Lil Baby") == ["Lil Baby"]


def test_lil_baby_comes_first_then_his_albums_and_songs():
    s = Suggester(Catalog(ROWS), {"lil baby": "Lil Baby"})
    out = s.suggest("lil baby")
    assert out["top"]["kind"] == "artist" and out["top"]["name"] == "Lil Baby" and out["top"]["folder"] == "Lil Baby"
    assert out["top"]["songs"] == 5  # his own, the duo, and the three he's featured on
    assert [a["name"] for a in out["albums"]][:2] == ["My Turn", "Drip Too Hard"] or {"My Turn", "Drip Too Hard"} <= {a["name"] for a in out["albums"]}
    titles = [x["title"] for x in out["songs"]]
    assert "bank account" not in titles[:4]  # Lil Uzi Vert and Baby Keem aren't Lil Baby
    assert {"Get Ugly", "Heatin Up", "Drip Too Hard"} <= set(titles)


def test_plays_nudge_ties_and_typing_is_forgiving():
    s = Suggester(Catalog(ROWS))
    plays = {"Lil Baby/My Turn/02 Heatin Up.flac": 40}
    assert s.suggest("lil baby", plays)["songs"][0]["title"] == "Heatin Up"
    assert s.suggest("asap")["top"]["name"] == "A$AP Rocky"
    assert s.suggest("beyonce")["top"]["name"] == "Beyoncé"
    assert s.suggest("simon and garfunkel")["top"]["name"] == "Simon & Garfunkel"
    assert s.suggest("folk")["genres"][0]["name"] == "Folk"
    assert s.suggest("zzzz")["top"] is None


def test_a_typo_still_finds_the_artist_but_never_beats_an_exact_match():
    assert edits("radiohed", "radiohead", 2) == 1 and edits("garfukel", "garfunkel", 2) == 1
    assert edits("lemoande", "lemonade", 2) == 1  # two letters swapped is one mistake
    assert edits("abcdefgh", "zyxwvuts", 2) == 3  # gives up early
    assert near(["radiohed"], "radiohead") and near(["simon", "garfunkl"], "simon and garfunkel")
    assert not near(["lil"], "lul")  # short words must be right
    assert not near(["xadiohead"], "radiohead")  # the first letter has to be right
    rows = ROWS + [song("Radiohead/OK Computer/01 Airbag.flac", "Airbag", "Radiohead", "OK Computer", genre="Rock")]
    s = Suggester(Catalog(rows))
    assert s.suggest("radiohed")["top"]["name"] == "Radiohead"
    assert s.suggest("simon and garfunkl")["top"]["name"] == "Simon & Garfunkel"
    assert s.suggest("lemonda")["albums"][0]["name"] == "Lemonade"
    assert s.suggest("beyonse")["top"]["name"] == "Beyoncé"
    # Something that matches as typed: no typo guesses mixed in.
    assert s.suggest("lil uzi")["artists"][0]["name"] == "Lil Uzi Vert"
    assert [a["name"] for a in s.suggest("drake")["artists"]] == ["Drake"]  # not "Drip" (one letter off)
    assert s.suggest("qqqqqq")["top"] is None


def test_a_full_search_ranks_by_title_then_artist_then_album():
    tags = lambda r: r[3]["tags"]  # noqa: E731
    ranked = sorted(ROWS, key=lambda r: -song_rank("lil baby", tags(r), r[0]))
    assert ranked[0][3]["tags"]["artist"][0].startswith("Lil Baby")
    assert song_rank("lil baby", tags(ROWS[0]), ROWS[0][0]) < song_rank("lil baby", tags(ROWS[1]), ROWS[1][0])
    assert song_rank("drip too hard", tags(ROWS[3]), ROWS[3][0]) == 1.0


# ---- Through Codetta ------------------------------------------------------------------------------------

from tests.test_musicbrainz import PASSWORD, album_dir  # noqa: E402, F401 (fixture)
from tests.test_subsonic import client  # noqa: E402, F401 (fixture)


def test_suggestions_and_ranked_search_in_the_page(client):  # noqa: F811
    d = client.get("/api/search/suggest", params={"q": "open"}).json()
    assert set(d) == {"top", "artists", "albums", "songs", "genres", "playlists", "mixes"}
    assert d["songs"] and d["songs"][0]["track"]["path"].endswith(".flac")
    assert client.get("/api/search/suggest", params={"q": ""}).json()["top"] is None
    client.post("/api/playlists", json={"name": "Opening night", "paths": []})
    assert [p["name"] for p in client.get("/api/search/suggest", params={"q": "opening"}).json()["playlists"]] == ["Opening night"]
    r = client.get("/api/search", params={"q": "opening"}).json()
    assert r["tracks"] and r["search"]["total"] >= 1
