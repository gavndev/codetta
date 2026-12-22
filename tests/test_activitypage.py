"""The Activity page (/api/activity/page): filters, search and where each change was."""

import shutil

import pytest
from fastapi.testclient import TestClient

from codetta.core.activity import ActivityLog
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_musicbrainz import PASSWORD

A = "Band/Album"


@pytest.fixture
def client(tmp_path):
    d = tmp_path / "music" / A
    d.mkdir(parents=True)
    for n in (1, 2):
        shutil.copy2(FIXTURES_DIR / "sample.flac", d / f"0{n}.flac")
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config"))) as c:
        c.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c.music = tmp_path / "music"
        yield c


def page(c, **kw):
    r = c.get("/api/activity/page", params=kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_page_says_what_where_and_how_many(client):
    c = client
    assert page(c) == {"entries": [], "found": 0, "all": 0, "counts": {"tags": 0, "covers": 0, "files": 0, "imports": 0, "problems": 0}}
    c.patch("/api/tracks", json={"paths": [f"{A}/01.flac", f"{A}/02.flac"], "changes": {"genre": ["Shoegaze"]}}).raise_for_status()
    c.post("/api/files/delete", json={"paths": [f"{A}/02.flac"]}).raise_for_status()
    d = page(c)
    gone, edit = d["entries"]
    assert (edit["folder"], edit["here"], gone["folder"], gone["here"]) == (A, True, A, True) and "undo" not in edit
    assert d["found"] == d["all"] == 2 and d["counts"]["tags"] == d["counts"]["files"] == 1
    assert [e["id"] for e in page(c, group="files")["entries"]] == [gone["id"]]
    # An undo is filed with what it undid.
    c.post(f"/api/activity/{gone['id']}/undo").raise_for_status()
    files = page(c, group="files")["entries"]
    assert [e["kind"] for e in files] == ["undo", "delete"] and files[1]["undone"] and files[0]["can_undo"]
    # Words are looked for in the message, the file names and the values, all of them.
    assert [e["id"] for e in page(c, q="SHOE 01.fl")["entries"]] == [edit["id"]]
    assert page(c, q="shoegaze nothing")["found"] == 0
    more = page(c, limit=1)
    assert len(more["entries"]) == 1 and more["found"] == 3
    shutil.rmtree(c.music / A)
    assert page(c, group="tags")["entries"][0]["here"] is False


def test_problems_and_kinds_from_other_versions():
    log = ActivityLog()
    log.add("edit", "Edited 2 tracks", ok=False, files=["a/1.flac"], errors=[{"path": "a/2.flac", "error": "read-only"}])
    log.add("something-new", "Did a new thing", files=["a/1.flac"])
    log.add("undo", "Undid something long gone", undoes=999)
    d = log.page("problems")
    assert [e["message"] for e in d["entries"]] == ["Edited 2 tracks"] and d["counts"]["problems"] == 1 and d["counts"]["tags"] == 3
    assert log.page("covers")["entries"] == []


def test_bad_questions_are_turned_down(client):
    for bad in ({"group": "secrets"}, {"limit": 0}, {"limit": 5000}, {"q": "x" * 300}):
        assert client.get("/api/activity/page", params=bad).status_code == 422
