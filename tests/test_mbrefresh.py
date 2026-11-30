"""Refresh from MusicBrainz: only what changed since Codetta tagged the album, never hand edits
unless asked, one undoable write, and the background check that feeds Library health."""

import copy
import time

from codetta.core.engine import MetadataEngine
from codetta.core.mbrefresh import RefreshChecker, RefreshStore, changed_keys, fingerprint, hand_edits
from tests.test_musicbrainz import ALBUM, FOLDER, REL, album_dir, make_client, tags  # noqa: F401 (fixtures)


def changed_album(**titles):
    """ALBUM as MusicBrainz has it after someone edited it: new track titles and a new date."""
    rel = copy.deepcopy(ALBUM)
    for t in rel["media"][0]["tracks"]:
        if t["title"] in titles:
            t["title"] = t["recording"]["title"] = titles[t["title"]]
    return rel


def refresh(c, **extra):
    res = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "refresh": True, "fresh": True,
                                                              "cover": "none", **extra})
    assert res.status_code == 200, res.text
    return res.json()


def by_name(p):
    return {f["path"].rsplit("/", 1)[1]: f for f in p["files"]}


def wait_indexed(c):
    end = time.time() + 10
    while c.get("/api/library-health/summary").json()["indexing"]:
        assert time.time() < end
        time.sleep(0.05)


# --- Unit -----------------------------------------------------------------------------------


def test_fingerprint_notices_any_change():
    one = fingerprint([("t1", {"title": ["A"], "date": ["2024"]}), ("t2", {"title": ["B"], "date": ["2024"]})])
    same = fingerprint([("t2", {"title": ["B"], "date": ["2024"]}), ("t1", {"title": ["A"], "date": ["2024"]})])
    assert one == same  # order of tracks doesn't matter
    two = fingerprint([("t1", {"title": ["A"], "date": ["2025"]}), ("t2", {"title": ["B"], "date": ["2025"]}),
                       ("t1x", {"isrc": ["X"]})])
    assert changed_keys(one, two) == {"date", "isrc"}


def test_hand_edits_count_since_the_last_musicbrainz_write():
    tags_undo = lambda path, *keys: {"type": "tags", "files": {path: {"before": {k: [] for k in keys}, "after": {k: ["x"] for k in keys}}}}
    entries = [
        {"id": 1, "kind": "edit", "undo": tags_undo("a.flac", "title")},  # before the match: history
        {"id": 2, "kind": "musicbrainz", "undo": {"type": "multi", "parts": [tags_undo("a.flac", "title", "date"),
                                                                           {"type": "art", "files": {}}]}},
        {"id": 3, "kind": "edit", "undo": tags_undo("a.flac", "genre")},
        {"id": 4, "kind": "preset", "undo": tags_undo("b.flac", "comment")},
        {"id": 5, "kind": "edit", "undo": tags_undo("a.flac", "artist")},  # undone below: doesn't count
        {"id": 6, "kind": "undo", "undoes": 5, "undo": tags_undo("a.flac", "artist")},
        {"id": 7, "kind": "edit", "undo": tags_undo("elsewhere.flac", "title")},
    ]
    assert hand_edits(entries, {5}, ["a.flac", "b.flac"]) == {"a.flac": {"genre"}, "b.flac": {"comment"}}


def test_checker_goes_slowly_and_skips_what_it_cant_check():
    store = RefreshStore(None)
    calls = []

    def check(folder):
        calls.append(folder)
        if folder == "busy":
            raise OSError("MusicBrainz is busy")
        return None if folder == "gone" else {"release": REL, "changes": 2, "keys": ["title"], "album": "A",
                                               "artist": "B", "tracks": 3}

    on = {"v": False}
    checker = RefreshChecker(store, lambda: ["a", "gone"], check, lambda: on["v"])
    assert checker.step() is False and calls == []  # switched off: nothing asked
    on["v"] = True
    assert checker.step() and checker.step() and not checker.step()  # each album once, then nothing due
    assert calls == ["a", "gone"]
    assert [u["folder"] for u in store.updates()] == ["a"]
    store.remember(REL, {})  # the album was updated: the finding goes
    assert store.updates() == []
    busy = RefreshChecker(store, lambda: ["busy"], check, lambda: True)
    assert busy.step() is False and "busy" not in store.checked_at()  # tried again later, not skipped for a month


# --- Through the API ------------------------------------------------------------------------


def test_refresh_offers_only_what_changed_since(make_client):
    c = make_client()
    assert c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover": "none"}).json()["updated"] == 3
    p = refresh(c)
    assert p["refresh"] == {"seen": True, "changed": [], "held": 0}
    assert not any(f["changes"] for f in p["files"])

    c.fake.releases[REL] = changed_album(Middle="Middle (Reprise)")
    p = refresh(c)
    assert p["refresh"]["seen"] and p["refresh"]["changed"] == ["title"]
    files = by_name(p)
    assert files["02.mp3"]["changes"] == {"title": {"old": ["Middle"], "new": ["Middle (Reprise)"]}}
    assert files["01.flac"]["changes"] == {} and files["03.m4a"]["changes"] == {}
    assert sum("/release/" in u for u in c.fake.urls) >= 2  # asked MusicBrainz again, not a cached answer

    res = c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "refresh": True, "cover": "none"}).json()
    assert res["updated"] == 1 and tags(c, "02.mp3")["title"] == ["Middle (Reprise)"]
    entry = c.get("/api/activity").json()[0]
    assert entry["kind"] == "musicbrainz" and entry["message"].startswith("Updated 02.mp3 from MusicBrainz")
    assert refresh(c)["refresh"]["changed"] == []  # up to date now

    assert c.post(f"/api/activity/{entry['id']}/undo").json()["undone"] == 1
    assert tags(c, "02.mp3")["title"] == ["Middle"]


def test_refresh_keeps_tags_changed_by_hand(make_client):
    c = make_client()
    c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover": "none"})
    path = f"{FOLDER}/01.flac"
    assert c.patch("/api/tracks", json={"paths": [path], "changes": {"title": "Opening (my edit)"}}).status_code == 200
    c.fake.releases[REL] = changed_album(Opening="Opening Theme", Closing="Closing Theme")

    p = refresh(c)
    files = by_name(p)
    assert files["01.flac"]["changes"] == {}  # changed by hand since: left alone
    assert files["01.flac"]["held"]["title"]["new"] == ["Opening Theme"]
    assert files["03.m4a"]["changes"]["title"]["new"] == ["Closing Theme"]
    assert p["refresh"]["held"] == 1

    files = by_name(refresh(c, replace_hand=True))
    assert files["01.flac"]["changes"]["title"] == {"old": ["Opening (my edit)"], "new": ["Opening Theme"]}

    c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "refresh": True, "cover": "none"})
    assert tags(c, "01.flac")["title"] == ["Opening (my edit)"] and tags(c, "03.m4a")["title"] == ["Closing Theme"]


def test_refresh_of_an_album_codetta_never_tagged_shows_every_difference(make_client, album_dir):
    engine = MetadataEngine()
    for name in ("01.flac", "02.mp3", "03.m4a"):
        engine.update_tags(album_dir / FOLDER / name, {"musicbrainz_albumid": REL})
    c = make_client()
    p = refresh(c)
    assert p["refresh"] == {"seen": False, "changed": None, "held": 0}
    assert by_name(p)["01.flac"]["changes"]["title"] == {"old": ["opening"], "new": ["Opening"]}


def test_refresh_needs_a_matched_album(make_client):
    c = make_client()
    res = c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "refresh": True})
    assert res.status_code == 422 and "haven't been matched" in res.json()["detail"]
    c.put("/api/connections", json={"enabled": {"musicbrainz": False}})
    assert c.post("/api/musicbrainz/preview", json={"folder": FOLDER, "refresh": True}).status_code == 403


def test_background_check_shows_updates_in_library_health(make_client):
    c = make_client()
    c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "release": REL, "cover": "none"})
    wait_indexed(c)
    checker = c.app.state.mbrefresh
    end = time.time() + 10
    while checker.albums() != [FOLDER]:  # the index has read the new release IDs
        assert time.time() < end
        time.sleep(0.05)
    health = lambda: [i for i in c.get("/api/library-health").json()["issues"] if i["check"] == "mb_updates"]

    assert checker.step() and not checker.step()  # checked once, then not again for a month
    assert health() == []  # nothing new on MusicBrainz

    c.fake.releases[REL] = changed_album(Closing="Closing Time")
    checker.store.db.execute("UPDATE checks SET checked = 0")  # a month later
    assert checker.step()
    [issue] = health()
    assert issue["folder"] == FOLDER and issue["message"] == "Updates for 1 track"
    assert issue["detail"] == ["Title"] and "refresh" in issue["actions"] and issue["album"] == "Fixture Album"

    c.post("/api/musicbrainz/apply", json={"folder": FOLDER, "refresh": True, "cover": "none"})
    assert health() == []  # updated: gone from the list

    c.put("/api/library-health/settings", json={"disabled": ["mb_updates"]})
    checker.store.db.execute("UPDATE checks SET checked = 0")
    urls = len(c.fake.urls)
    assert checker.step() is False and len(c.fake.urls) == urls  # switched off: MusicBrainz isn't asked
