"""What the security pass before 1.0 found (December 2026), each closed for good."""

import stat
import zipfile

import pytest
from fastapi.testclient import TestClient

from codetta.core import backup
from codetta.core.auth import LoginRateLimiter
from codetta.core.library import Library, LibraryPathError, is_special, music_only
from codetta.web.app import Settings, create_app
from tests.conftest import FIXTURES_DIR
from tests.test_people import rest

OWNER, KID, MIA = ("owner", "correct horse 1"), ("kid", "kids password 1"), ("mia", "mias password 1")
SECRET = "@inbox/New/secret.flac"


@pytest.fixture
def home(tmp_path):
    """An owner, a listener (kid) and a library manager (mia), with music in the library and in the Inbox."""
    data = (FIXTURES_DIR / "sample.flac").read_bytes()
    for f in ("music/A/1.flac", "inbox/New/secret.flac", "config/deleted/x/gone.flac"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_bytes(data)
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", inbox_dir=tmp_path / "inbox"))
    with TestClient(app) as owner:
        owner.post("/api/auth/setup", json=dict(zip(("username", "password"), OWNER)))
        out = {"owner": owner, "app": app, "config": tmp_path / "config"}
        for name, pw in (KID, MIA):
            pid = owner.post("/api/people", json={"username": name, "password": pw}).json()["id"]
            if name == "mia":
                owner.put(f"/api/people/{pid}", json={"manager": True})
            out[name] = TestClient(app)
            assert out[name].post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        yield out


@pytest.mark.parametrize("prefix", ["", "/", "./", ".//", "/./", "././"])
@pytest.mark.parametrize("area", ["@inbox/New", "@deleted/x"])
def test_a_listener_never_sees_the_inbox_however_its_spelled(home, prefix, area):
    file = "secret.flac" if "inbox" in area else "gone.flac"
    for url, path in (("/api/browse", f"{prefix}{area}"), ("/api/stream", f"{prefix}{area}/{file}"), ("/api/track", f"{prefix}{area}/{file}"),
                      ("/api/art", f"{prefix}{area}/{file}"), ("/api/lyrics", f"{prefix}{area}/{file}"), ("/api/motion", f"{prefix}{area}/{file}")):
        assert home["kid"].get(url, params={"path": path}).status_code in (400, 403), url
    assert home["owner"].get("/api/browse", params={"path": area}).status_code == 200
    assert home["mia"].get("/api/browse", params={"path": area}).status_code == 200


def test_a_listener_cant_reach_the_inbox_through_a_queue_or_a_playlist(home):
    kid, owner = home["kid"], home["owner"]
    kid.put("/api/queue", json={"paths": [SECRET, "A/1.flac"], "current": 0, "device": "x"})
    assert [t["path"] for t in kid.get("/api/queue").json()["tracks"]] == ["A/1.flac"]
    assert kid.post("/api/playlists", json={"name": "x", "paths": [SECRET]}).status_code == 400
    assert kid.post("/api/yours/star", json={"paths": [SECRET]}).status_code == 400
    assert kid.post("/api/played", json={"path": SECRET}).status_code == 400
    owner.put("/api/queue", json={"paths": [SECRET], "current": 0, "device": "x"})  # the owner still can
    assert [t["path"] for t in owner.get("/api/queue").json()["tracks"]] == [SECRET]


def test_listeners_are_told_apart_where_paths_are_resolved(tmp_path):
    lib = Library(tmp_path / "music", tmp_path / "inbox")
    assert all(is_special(p) for p in ("@inbox", "/@inbox/x", "./@inbox", ".//./@deleted/x")) and not is_special("A/@inbox")
    token = music_only.set(True)
    try:
        for path in ("@inbox/x", "./@inbox/x", "@deleted"):
            with pytest.raises(LibraryPathError):
                lib.resolve(path)
        assert lib.resolve("@Artist/x").parent.name == "@Artist"  # an ordinary folder that starts with an @
    finally:
        music_only.reset(token)
    assert lib.resolve("@inbox/x").name == "x"


def test_signing_in_as_yourself_doesnt_buy_more_guesses_at_someone_else(home):
    c, codes = TestClient(home["app"]), []
    for i in range(12):
        codes.append(c.post("/api/auth/login", json={"username": "owner", "password": f"guess {i}"}).status_code)
        if i % 4 == 3:
            c.post("/api/auth/login", json=dict(zip(("username", "password"), KID)))
    assert codes[:5] == [401] * 5 and set(codes[5:]) == {429}


def test_your_own_slips_are_forgotten_once_youre_in():
    limiter = LoginRateLimiter()
    for _ in range(4):
        limiter.failed("1.2.3.4", "Owner ")
    limiter.succeeded("1.2.3.4", "owner")
    for _ in range(4):
        limiter.failed("1.2.3.4", "owner")
    assert limiter.retry_after("1.2.3.4") == 0


def test_a_library_manager_changes_their_own_password_and_only_theirs(home):
    mia = home["mia"]
    assert mia.post("/api/auth/password", json={"current_password": OWNER[1], "new_password": "stolen pass 1"}).status_code == 401
    assert mia.post("/api/auth/password", json={"current_password": MIA[1], "new_password": "mias new pass 1"}).status_code == 200
    fresh = TestClient(home["app"])
    assert fresh.post("/api/auth/login", json={"username": "mia", "password": MIA[1]}).status_code == 401
    assert fresh.post("/api/auth/login", json={"username": "mia", "password": "mias new pass 1"}).status_code == 200
    assert fresh.post("/api/auth/login", json=dict(zip(("username", "password"), OWNER))).status_code == 200


def test_a_restored_backup_keeps_accounts_and_keys_private(home, tmp_path):
    out = tmp_path / "b.zip"
    backup.make(home["config"], out, "1")
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and "auth.json" in zipfile.ZipFile(out).namelist()
    new = tmp_path / "new"
    new.mkdir()
    backup.stage(out, new, 99)
    assert stat.S_IMODE((new / backup.PENDING).stat().st_mode) == 0o700
    backup.mark_ready(new)
    backup.apply_pending(new)
    for name in ("auth.json", "people.json"):
        assert stat.S_IMODE((new / name).stat().st_mode) == 0o600


def test_files_an_older_restore_left_open_are_closed_at_startup(tmp_path):
    config = tmp_path / "config"
    (config / "people/ab").mkdir(parents=True)
    (tmp_path / "music").mkdir()
    for name in ("auth.json", "people/ab/listenbrainz.json"):
        (config / name).write_text("{}")
        (config / name).chmod(0o664)
    create_app(Settings(music_dir=tmp_path / "music", config_dir=config))
    assert {stat.S_IMODE((config / n).stat().st_mode) for n in ("auth.json", "people/ab/listenbrainz.json")} == {0o600}


@pytest.mark.parametrize("header,value,status", [
    ("X-Forwarded-For", "8.8.8.8", 403), ("X-Forwarded-For", "192.168.1.9, 8.8.8.8", 403), ("X-Real-IP", "2001:4860:4860::8888", 403),
    ("X-Forwarded-For", "192.168.1.9", 200), ("X-Forwarded-For", "100.101.102.103", 200)])
def test_a_proxy_doesnt_open_first_run_setup_to_the_internet(tmp_path, header, value, status):
    (tmp_path / "music").mkdir()
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config")), client=("172.18.0.2", 5000)) as c:
        assert c.post("/api/auth/setup", json={"username": "me", "password": "long enough 1"}, headers={header: value}).status_code == status


def test_the_host_header_never_decides_what_is_public(home):
    c = TestClient(home["app"])
    for host in ("x/static/?", "x/static/#", "x/api/auth/?", "x?"):
        assert c.get("/api/people", headers={"Host": host}).status_code == 401


def test_music_apps_of_a_listener_stay_in_the_library(home):
    home["owner"].put("/api/subsonic", json={"enabled": True})
    pw = home["kid"].get("/api/me/music-apps").json()["password"]
    from codetta.core.subsonic import make_id
    for raw in ("@inbox/New", "./@inbox/New", "./@inbox"):
        assert rest(home["kid"], "getMusicDirectory", "kid", pw, id=make_id("d", raw))["status"] == "failed"
