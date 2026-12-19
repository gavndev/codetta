"""Preferences kept with the account, so every browser someone signs in on matches."""

import pytest
from fastapi.testclient import TestClient

from codetta.core.prefs import PrefStore
from codetta.web.app import Settings, create_app

PASSWORD = "correct horse 1"


def test_store_keeps_known_choices_per_person_and_resets(tmp_path):
    f = tmp_path / "prefs.json"
    s = PrefStore(f)
    s.set("ann", {"codetta-album-bg": "solid", "codetta-theme": "dark"})
    s.set("bob", {"codetta-theme": "light"})
    s.set("ann", {"codetta-theme": None})  # back to the default: kept as a reset, not forgotten
    again = PrefStore(f)
    assert again.get("ann") == {"codetta-album-bg": "solid", "codetta-theme": None}
    assert again.get("bob") == {"codetta-theme": "light"}
    for bad in ({"codetta-volume": "0.5"}, {"codetta-theme": "x" * 65}, {"codetta-theme": "<script>"}, {"anything": "1"}):
        with pytest.raises(ValueError):
            s.set("ann", bad)
    s.forget("bob")
    assert PrefStore(f).get("bob") == {}
    f.write_text("not json")
    assert PrefStore(f).get("ann") == {}


def test_routes_are_per_account_and_private(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    with TestClient(create_app(Settings(music_dir=music, config_dir=tmp_path / "config"))) as owner:
        assert owner.get("/api/account/prefs").status_code == 401
        owner.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        assert owner.get("/api/account/prefs").json() == {"prefs": {}}
        res = owner.put("/api/account/prefs", json={"prefs": {"codetta-album-bg": "gradient"}})
        assert res.json()["prefs"] == {"codetta-album-bg": "gradient"}
        assert owner.put("/api/account/prefs", json={"prefs": {"codetta-volume": "1"}}).status_code == 422
        # A listener has their own, and starts with none of the owner's.
        owner.post("/api/people", json={"username": "kid", "password": "kids pw 12"})
        kid = TestClient(owner.app)
        kid.post("/api/auth/login", json={"username": "kid", "password": "kids pw 12"})
        assert kid.get("/api/account/prefs").json() == {"prefs": {}}
        kid.put("/api/account/prefs", json={"prefs": {"codetta-theme": "dark"}})
        assert owner.get("/api/account/prefs").json()["prefs"] == {"codetta-album-bg": "gradient"}
        # Signed in again elsewhere: the same choices.
        other = TestClient(owner.app)
        other.post("/api/auth/login", json={"username": "owner", "password": PASSWORD})
        assert other.get("/api/account/prefs").json()["prefs"] == {"codetta-album-bg": "gradient"}


def test_the_page_and_the_server_keep_the_same_list():
    import re

    from codetta.core.prefs import SYNCED
    from codetta.web.common import STATIC_DIR

    js = (STATIC_DIR / "js" / "prefsync.js").read_text()
    names = set(re.findall(r'"(codetta-[a-z-]+)"', js[js.index("new Set(["):js.index("]);")]))
    assert names == SYNCED
