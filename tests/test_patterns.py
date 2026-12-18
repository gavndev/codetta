"""The pattern language: functions in Organize's names (core/patterns.py, core/organize.py)."""

import pytest
import shutil

from fastapi.testclient import TestClient

from codetta.core import patterns
from codetta.core.organize import Source, check_pattern, render
from codetta.core.patterns import FUNCTIONS, PatternError, evaluate, parse
from codetta.core.engine import MetadataEngine
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

BEATLES = {"albumartist": ["The Beatles"], "artist": ["The Beatles"], "album": ["Abbey Road"],
           "title": ["Here Comes the Sun"], "tracknumber": ["7/17"], "date": ["1969-09-26"], "genre": ["rock"]}


def text(pattern, **tags):
    return evaluate(parse(pattern), lambda expr: next((tags.get(k.strip(), "") for k in expr.split("|")
                                                        if tags.get(k.strip(), "")), ""))


def path(pattern, tags=BEATLES, rel="Old/old name.flac", multi=False):
    return render(pattern, Source(rel, tags, "flac"), multi)


@pytest.mark.parametrize(("pattern", "tags", "out"), [
    ("$if({c},yes,no)", {"c": "1"}, "yes"),
    ("$if({c},yes,no)", {}, "no"),
    ("$if({c},yes)", {}, ""),
    ("$if2({a},{b},none)", {"b": "B"}, "B"),
    ("$if3({a},{b},none)", {}, "none"),
    ("$eq({a},Single)", {"a": "single"}, "1"),
    ("$eq({a},album)", {"a": "single"}, ""),
    ("$not({a})", {}, "1"),
    ("$and({a},{b})", {"a": "1"}, ""),
    ("$or({a},{b})", {"a": "1"}, "1"),
    ("$left({d},4)", {"d": "1969-09-26"}, "1969"),
    ("$right({c},3)", {"c": "PCS 7088"}, "088"),
    ("$right({c},0)", {"c": "PCS"}, ""),
    ("$substr({t},0,4)", {"t": "Here Comes"}, "Here"),
    ("$substr({t},5)", {"t": "Here Comes"}, "Comes"),
    ("$trim({t})", {"t": "  x  "}, "x"),
    ("$upper({g})", {"g": "rock"}, "ROCK"),
    ("$lower({g})", {"g": "ROCK"}, "rock"),
    ("$caps({t})", {"t": "hERE comes (the) SUN"}, "Here Comes (The) Sun"),
    ("$caps2({t})", {"t": "here comes AC/DC"}, "Here Comes AC/DC"),
    ("$swapprefix({a})", {"a": "The Beatles"}, "Beatles, The"),
    ("$swapprefix({a})", {"a": "A Tribe Called Quest"}, "Tribe Called Quest, A"),
    ("$swapprefix({a})", {"a": "Theory of a Deadman"}, "Theory of a Deadman"),
    ("$swapprefix({a})", {"a": "The"}, "The"),
    ("$swapprefix({a},Die,Les)", {"a": "Die Ärzte"}, "Ärzte, Die"),
    ("$swapprefix({a},Die)", {"a": "The Beatles"}, "The Beatles"),
    ("$stripprefix({a})", {"a": "the Beatles"}, "Beatles"),
    ("$initial({a})", {"a": "beatles"}, "B"),
    ("$initial({a})", {"a": "Ólafur Arnalds"}, "O"),
    ("$initial({a})", {"a": "2Pac"}, "#"),
    ("$initial($stripprefix({a}))", {"a": "The Beatles"}, "B"),
    ("$ascii({a})", {"a": "Björk Guðmundsdóttir"}, "Bjork Gudmundsdottir"),
    ("$ascii({a})", {"a": "Straße Ærøskøbing"}, "Strasse AEroskobing"),
    ("$ascii({a})", {"a": "坂本"}, "__"),
    ("$num({n},2)", {"n": "7/17"}, "07"),
    ("$num({n},3)", {"n": "12"}, "012"),
    ("$num({n},2)", {"n": "side A"}, ""),
    ("$replace({t}, feat., ft.)", {"t": "Song feat. X"}, "Song ft. X"),
    ("$replace({t},a,1,b,2)", {"t": "abc"}, "12c"),
    ("$upper($left({a},3))", {"a": "beatles"}, "BEA"),
])
def test_each_function_does_what_it_says(pattern, tags, out):
    assert text(pattern, **tags) == out


def test_every_function_has_a_working_example():
    for name, fn in FUNCTIONS.items():
        assert f"${name}(" in fn.example
        parse(fn.example)  # no PatternError
        assert fn.does
    listed = patterns.function_list()
    assert [f["name"] for f in listed] == [f"${n}" for n in FUNCTIONS]


def test_quotes_commas_and_brackets_inside_a_function():
    assert text("$if({a},'Live, at last','(none)')") == "(none)"
    assert text("$if({a},'Live, at last',x)", a="1") == "Live, at last"
    assert text("$if({a},Rock ''n'' Roll,x)", a="1") == "Rock 'n' Roll"
    assert text("$replace({t},'(Remastered)',)", t="Song (Remastered)") == "Song "  # nothing: leave it empty


def test_outside_a_function_everything_is_plain_text_as_before():
    assert text("{a} ({y}), it's $5 100%", a="A", y="1999") == "A (1999), it's $5 100%"
    assert text("$notafunction") == "$notafunction"
    assert text("[{a} ($left({y},2))]", a="A", y="1999") == "A (19)"


def test_optional_parts_and_functions():
    # A [ ] disappears when a tag or a function in it comes out empty, as tags always did.
    assert text("{a}[ - $left({d},4)]", a="A") == "A"
    assert text("{a}[ - $left({d},4)]", a="A", d="2001-01-01") == "A - 2001"
    # $if2 that finds something keeps its [ ], even with an empty tag inside it.
    assert text("[($if2({x},{y}))]", y="Y") == "(Y)"
    assert text("$if({a},[{b}],none)", a="1") == ""


@pytest.mark.parametrize(("pattern", "message"), [
    ("$foo({a})/{title}", "There's no function called $foo."),
    ("$left({date})/{title}", "$left isn't used that way. For example: $left({date},4)"),
    ("$left({date},four)/{title}", "$left needs a number there. For example: $left({date},4)"),
    ("$left({date},4/{title}", "$left( needs a ) to close it."),
    ("$if({a},'open)/{title}", "A ' needs another ' to close it."),
    ("{title", "Every { needs a } and every [ needs a ]."),
    ("[{title}", "Every { needs a } and every [ needs a ]."),
    ("{title}]", "Every { needs a } and every [ needs a ]."),
    ("$upper(Music)/$lower(x)", "The file name part (after the last /) needs at least one tag, like {title}."),
])
def test_mistakes_say_what_is_wrong(pattern, message):
    with pytest.raises(PatternError) as e:
        check_pattern(pattern)
    assert str(e.value) == message


def test_a_tag_inside_a_function_counts_as_the_file_names_tag():
    assert check_pattern("{albumartist}/$num({tracknumber},2) $caps({title})")


def test_deep_nesting_and_huge_results_are_capped():
    deep = "$upper(" * 20 + "{title}" + ")" * 20
    with pytest.raises(PatternError, match="Too many"):
        parse(deep)
    parse("$upper(" * 15 + "{title}" + ")" * 15)
    grow = "$replace(" * 8 + "{t}" + ",a,aaaaaaaaaa)" * 8
    assert len(text(grow, t="a" * 200)) <= patterns.MAX_RESULT


def test_organize_names_with_functions():
    assert path("$swapprefix({albumartist})/{album}/$num({tracknumber},2) {title}") == \
        "Beatles, The/Abbey Road/07 Here Comes the Sun.flac"
    assert path("$initial($stripprefix({albumartist}))/{albumartist}/[$left({date},4) - ]{album}/{title}") == \
        "B/The Beatles/1969 - Abbey Road/Here Comes the Sun.flac"
    comp = {**BEATLES, "compilation": ["1"], "albumartist": ["Various Artists"]}
    assert path("$if({compilation},Compilations,{albumartist})/{album}/{title}", comp) == \
        "Compilations/Abbey Road/Here Comes the Sun.flac"


def test_a_slash_written_in_a_function_makes_a_folder_but_a_tags_own_slash_never_does():
    acdc = {**BEATLES, "albumartist": ["AC/DC"], "compilation": ["1"]}
    assert path("$if({compilation},Compilations/{albumartist},{albumartist})/{title}", acdc) == \
        "Compilations/AC_DC/Here Comes the Sun.flac"
    assert path("$upper({albumartist})/{title}", acdc) == "AC_DC/Here Comes the Sun.flac"


def test_names_from_functions_are_made_safe_like_any_other():
    evil = {**BEATLES, "albumartist": [".."], "album": ["@inbox"]}
    out = path("$if({albumartist},'..',x)/$lower({album})/'..'/{title}", evil)
    assert ".." not in out.split("/") and not any(p.startswith(("@", ".")) for p in out.split("/"))
    assert path("$if({nothing},x,'..')/{title}").split("/")[0] != ".."


def test_empty_functions_dont_get_the_unknown_artist_stand_in():
    # A {tag} on its own gets "Unknown Artist" when empty; inside a function, empty means empty
    # (so $if can test it), and an empty folder is just left out.
    bare = {"title": ["Song"]}
    assert path("{albumartist}/{title}", bare) == "Unknown Artist/Song.flac"
    assert path("$upper({albumartist})/{title}", bare) == "Song.flac"
    assert path("$if({albumartist},{albumartist},No artist)/{title}", bare) == "No artist/Song.flac"


def test_settings_list_the_functions_and_the_live_example_uses_them(tmp_path):
    (tmp_path / "music").mkdir()
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False))) as c:
        fns = c.get("/api/organize/settings").json()["functions"]
        assert {"name": "$swapprefix", "example": "$swapprefix({albumartist})",
                "does": FUNCTIONS["swapprefix"].does} in fns
        ex = c.post("/api/organize/example", json={"pattern": "$upper({albumartist})/{title}"}).json()
        assert ex["ok"] and ex["single"] == "KŌSEI MORI/Harbour Lights.flac"
        bad = c.post("/api/organize/example", json={"pattern": "$nope({title})"}).json()
        assert bad == {"ok": False, "error": "There's no function called $nope."}
        assert c.put("/api/organize/settings", json={"pattern": "$nope({title})"}).status_code == 422
        saved = c.put("/api/organize/settings", json={"pattern": "$initial({albumartist})/{albumartist}/{title}"})
        assert saved.status_code == 200 and saved.json()["pattern"] == "$initial({albumartist})/{albumartist}/{title}"


# ---- Fill a tag from a pattern (/api/tracks/format) ---------------------------------------------

def _album(tmp_path):
    music = tmp_path / "music"
    (music / "A").mkdir(parents=True)
    engine = MetadataEngine()
    songs = {"01.flac": {"title": "here comes the sun", "artist": ["The Beatles", "billy preston"], "albumartist": "The Beatles",
                         "date": "1969-09-26", "label": "Apple", "catalognumber": "PCS 7088"},
             "02.flac": {"title": "something", "artist": "The Beatles", "albumartist": None, "date": "1969"}}
    for name, tags in songs.items():
        shutil.copy2(FIXTURES_DIR / "sample.flac", music / "A" / name)
        engine.update_tags(music / "A" / name, tags)
    return music, engine


def test_fill_a_tag_previews_writes_and_undoes(tmp_path):
    music, engine = _album(tmp_path)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        body = {"folder": "A", "tag": "albumartistsort", "pattern": "$swapprefix({albumartist})"}
        d = c.post("/api/tracks/format", json=body).json()
        # 02 has no album artist: the pattern is empty for it, so it keeps its tag (none).
        assert (d["tracks"], d["changing"], d["empty"]) == (2, 1, 1)
        assert d["preview"] == [{"path": "A/01.flac", "changes": [{"key": "albumartistsort", "old": "", "new": "Beatles, The"}]}]
        assert "albumartistsort" not in engine.load_metadata(music / "A/01.flac").tags  # a preview writes nothing
        done = c.post("/api/tracks/format", json={**body, "dry_run": False}).json()
        assert done["changed"] == 1 and done["failed"] == 0
        assert engine.load_metadata(music / "A/01.flac").tags["albumartistsort"] == ["Beatles, The"]
        entry = c.get("/api/activity", params={"limit": 1}).json()[0]
        assert entry["message"] == "Fill a tag: albumartistsort = $swapprefix({albumartist}) in 1 song"
        assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
        assert "albumartistsort" not in engine.load_metadata(music / "A/01.flac").tags


def test_fill_a_tag_from_itself_keeps_every_value(tmp_path):
    music, engine = _album(tmp_path)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        c.post("/api/tracks/format", json={"folder": "A", "tag": "artist", "pattern": "$caps({artist})", "dry_run": False})
        assert engine.load_metadata(music / "A/01.flac").tags["artist"] == ["The Beatles", "Billy Preston"]
        c.post("/api/tracks/format", json={"folder": "A", "tag": "date", "pattern": "$left({date},4)", "dry_run": False})
        assert engine.load_metadata(music / "A/01.flac").tags["date"] == ["1969"]
        c.post("/api/tracks/format", json={"paths": ["A/01.flac"], "tag": "catno", "pattern": "{label}[ {catalognumber}]",
                                            "dry_run": False})  # catno: the catalognumber tag, as Organize knows it
        assert engine.load_metadata(music / "A/01.flac").tags["catalognumber"] == ["Apple PCS 7088"]


def test_fill_a_tag_turns_down_what_it_cant_do(tmp_path):
    music, _ = _album(tmp_path)
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        def post(**kw):
            return c.post("/api/tracks/format", json={"folder": "A", "tag": "title", "pattern": "{title}", **kw})
        assert post(pattern="$nope({title})").json()["detail"] == "There's no function called $nope."
        assert post(tag="metadata_block_picture").status_code == 422  # cover art isn't text
        assert post(tag="../x").status_code == 422
        assert post(folder="nowhere").status_code in (404, 422)
        assert post().json()["changing"] == 0  # the same as before: nothing to write
