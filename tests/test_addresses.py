"""Server addresses as people type them: tidied, or turned down in words, and never a crash."""

import http.client

import pytest
from fastapi.testclient import TestClient

from codetta.core import audiomuse, lidarr, mediaserver, slskd
from codetta.core.addresses import address_problem, with_scheme
from codetta.core.push import check_url
from codetta.web.app import Settings, create_app

BAD = ["http://", "https:///", "http://my server:4533", "http://[::1", "http://user:pw@host", "ftp://host", "http://a..b", "http://host/?a=1"]


@pytest.mark.parametrize(("typed", "url"), [
    ("navidrome:4533", "http://navidrome:4533"), (" http://192.168.1.50:8096/ ", "http://192.168.1.50:8096"),
    ("https://music.example.com/navidrome", "https://music.example.com/navidrome"), ("http://[::1]:80", "http://[::1]:80"),
    ("my_server:80", "http://my_server:80"), ("", "")])
def test_good_addresses(typed, url):
    assert with_scheme(typed) == url
    assert not url or address_problem(url) == ""


@pytest.mark.parametrize("typed", BAD)
def test_bad_addresses(typed):
    assert address_problem(with_scheme(typed)) == "address"
    if "?" not in typed:
        with pytest.raises(ValueError, match="should look like"):
            check_url(typed)


@pytest.mark.parametrize("typed", ["http://host:port", "http://host:99999"])
def test_a_port_is_a_number(typed):
    assert address_problem(typed) == "port"


def test_a_webhook_may_carry_a_key():
    assert check_url("https://example.com/hook?token=abc", webhook=True) == "https://example.com/hook?token=abc"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "music").mkdir()
    with TestClient(create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False))) as c:
        yield c


@pytest.mark.parametrize("typed", [*BAD, "http://host:port"])
def test_every_connection_explains_a_bad_address(client, typed):
    for path, body in (("/api/navidrome/sync", {"username": "gav", "password": "pw"}), ("/api/mediaserver/settings", {"kind": "subsonic"}),
                       ("/api/lidarr/settings", {}), ("/api/slskd/settings", {}), ("/api/audiomuse", {})):
        res = client.put(path, json={**body, "url": typed})
        assert res.status_code == 422, (path, res.text)
        assert "should" in res.json()["detail"], (path, res.text)


@pytest.mark.parametrize(("module", "error"), [(mediaserver, mediaserver.ServerError), (lidarr, lidarr.LidarrError),
                                               (slskd, slskd.SlskdError), (audiomuse, audiomuse.AudioMuseError)])
def test_something_that_isnt_a_web_server(module, error, monkeypatch):
    """An SSH port, say, answers in its own words."""
    def answer(*args, **kwargs):
        raise http.client.BadStatusLine("SSH-2.0-OpenSSH")
    monkeypatch.setattr(module.own_server_opener, "open", answer)
    with pytest.raises(error, match="Couldn't reach"):
        module.http_request("GET", "http://host:22", {}, None)


def test_broken_text_is_refused_not_a_crash(client):
    """Half an emoji, cut off by another program."""
    res = client.post("/api/playlists", content=b'{"name": "a\\ud83d", "paths": []}', headers={"Content-Type": "application/json"})
    assert res.status_code == 422 and "broken character" in res.json()["detail"][0]["msg"]


def test_an_error_never_repeats_what_was_sent(client):
    res = client.put("/api/navidrome/sync", json={"username": "gav", "password": "s3cret" * 200})
    assert res.status_code == 422 and "s3cret" not in res.text
    assert res.json()["detail"][0]["msg"] and res.json()["detail"][0]["loc"] == ["body", "password"]
