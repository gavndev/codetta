"""Picard's tagger scripts (issue #40): pasted in as they are, run before the naming pattern, and run
on the files with a preview and undo."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codetta.core.engine import MetadataEngine
from codetta.core.organize import Source, plan_moves
from codetta.core.patterns import run_tagger
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR

# jpfieber's SOURCE script (issue #40), with Picard's Persistent Variables plugin.
SOURCE = """$set_a(_source,SLSK)
$set_a(_letter,$firstalphachar($get_a(_source)))
$set(source,$if2(%source%,$get_a(_source)))"""


def test_set_changes_tags_and_underscore_names_stay_hidden():
    album = {}
    changes, hidden = run_tagger([SOURCE], {"title": ["Song"]}, album=album)
    assert changes == {"source": ["SLSK"]} and hidden == {} and album == {"_source": "SLSK", "_letter": "S"}
    assert run_tagger([SOURCE], {"source": ["CD"]}, album={})[0] == {}  # a source already there stays
    changes, hidden = run_tagger(
        ["$set(_category,$if($eq(%releasetype%,album),Albums,Other))", "$delete(comment)$setmulti(genre,Rock; Pop)",
         "$copy(albumartistsort,artistsort)$set(title,$upper(%title%))"],
        {"releasetype": ["album"], "comment": ["rip"], "artistsort": ["Beatles, The"], "genre": ["Rock"], "title": ["help"]})
    assert hidden == {"_category": "Albums"}
    assert changes == {"comment": None, "genre": ["Rock", "Pop"], "albumartistsort": ["Beatles, The"], "title": ["HELP"]}
    # A later script reads what an earlier one set.
    assert run_tagger(["$set(album,New)", "$set(title,%album%)"], {"album": ["Old"], "title": ["x"]})[0] == {"album": ["New"], "title": ["New"]}


def test_organize_runs_them_before_naming():
    """Picard's order: tagger scripts, then the naming script, which sees their values, their
    %_hidden% variables and what $set_a kept for the album."""
    src = [Source("in/a.flac", {"albumartist": ["Band"], "album": ["Rec"], "title": ["Song"], "releasetype": ["album"]}, "flac"),
           Source("in/b.flac", {"albumartist": ["Band"], "album": ["Rec"], "title": ["Other"], "releasetype": ["album"]}, "flac")]
    category = "$set(_category,$if($eq(%releasetype%,album),Albums,Other))"
    naming = "%_category%/$get_a(_source)/%albumartist%/%album%/%title% \\(%source%\\)"
    dests = [m.dst for m in plan_moves(Path("/nowhere"), src, naming, scripts=[SOURCE, category])]
    assert dests == ["Albums/SLSK/Band/Rec/Song (SLSK).flac", "Albums/SLSK/Band/Rec/Other (SLSK).flac"]
    assert [m.dst for m in plan_moves(Path("/nowhere"), src, "%albumartist%/%title%")] == ["Band/Song.flac", "Band/Other.flac"]


@pytest.fixture
def lib(tmp_path):
    music = tmp_path / "music"
    album = music / "Band" / "Rec"
    album.mkdir(parents=True)
    engine = MetadataEngine()
    for n in (1, 2):
        f = album / f"0{n}.flac"
        shutil.copy2(FIXTURES_DIR / "sample.flac", f)
        engine.update_tags(f, {"title": f"Song {n}", "albumartist": "Band", "album": "Rec", "comment": "rip"})
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config", auth=False))) as c:
        yield c, album, engine


def test_saved_in_settings_and_used_by_organize(lib):
    c, album, _ = lib
    assert c.get("/api/tagger-scripts").json() == {"scripts": []}
    bad = c.put("/api/tagger-scripts", json={"scripts": [{"name": "Broken", "script": "$set(x,$upper("}]})
    assert bad.status_code == 422 and "Broken" in bad.json()["detail"]
    saved = c.put("/api/tagger-scripts", json={"scripts": [{"name": "SOURCE", "script": SOURCE}, {"name": "Off", "script": "$set(title,X)", "on": False}]})
    assert [(s["name"], s["on"]) for s in saved.json()["scripts"]] == [("SOURCE", True), ("Off", False)]
    moves = c.post("/api/organize/preview", json={"folder": "Band/Rec", "pattern": "$get_a(_source)/%album%/%title%"}).json()["moves"]
    assert [m["dst"] for m in moves] == ["SLSK/Rec/Song 1.flac", "SLSK/Rec/Song 2.flac"]  # the one that's off didn't run


def test_run_on_the_files_shows_first_then_writes_and_undo_puts_back(lib):
    c, album, engine = lib
    assert c.post("/api/tagger-scripts/run", json={"folder": "Band/Rec"}).status_code == 422  # none on yet
    c.put("/api/tagger-scripts", json={"scripts": [{"name": "SOURCE", "script": SOURCE}, {"name": "Tidy", "script": "$delete(comment)"}]})
    preview = c.post("/api/tagger-scripts/run", json={"folder": "Band/Rec"}).json()
    assert preview["changes"][0] == {"path": "Band/Rec/01.flac", "changes": {"source": ["SLSK"], "comment": None}}
    assert engine.load_metadata(album / "01.flac").tags.get("comment") == ["rip"]  # a preview writes nothing
    done = c.post("/api/tagger-scripts/run", json={"folder": "Band/Rec", "dry_run": False}).json()
    assert done["changed"] == 2 and not done["errors"]
    tags = engine.load_metadata(album / "02.flac").tags
    assert tags["source"] == ["SLSK"] and "comment" not in tags
    entry = next(e for e in c.get("/api/activity").json() if "tagger scripts" in e["message"])
    assert entry["can_undo"]
    assert c.post(f"/api/activity/{entry['id']}/undo").status_code == 200
    tags = engine.load_metadata(album / "02.flac").tags
    assert tags.get("comment") == ["rip"] and "source" not in tags
