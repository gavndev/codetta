"""Phone notifications: ntfy, Gotify and webhooks get the kinds you chose, nothing leaves while the
connection is off, secrets never come back to the page, and a service that stops answering says so once."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from codetta.core.mediaserver import ServerError
from codetta.web.app import Settings, create_app


class FakePush:
    def __init__(self):
        self.sent = []
        self.status = 200
        self.down = False

    def __call__(self, method, url, headers, body):
        if self.down:
            raise ServerError("Couldn't reach the server: connection refused")
        self.sent.append((url, headers, json.loads(body)))
        return self.status, b"{}"


@pytest.fixture
def env(tmp_path):
    (tmp_path / "music").mkdir()
    fake = FakePush()
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", auth=False), push_request=fake)
    with TestClient(app) as c:
        yield c, fake, app, tmp_path / "config"


def wait_for(cond, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_nothing_is_sent_until_its_connection_is_on(env):
    c, fake, app, _ = env
    assert c.put("/api/push/settings", json={"service": "ntfy", "topic": "my-codetta"}).status_code == 200
    assert c.post("/api/push/test").status_code in (403, 409)
    app.state.notices.add("inbox", "Waiting", "x")
    time.sleep(0.2)
    assert fake.sent == []


def test_ntfy_gets_the_kinds_you_chose(env):
    c, fake, app, config = env
    c.put("/api/connections", json={"enabled": {"push": True}})
    out = c.put("/api/push/settings", json={"service": "ntfy", "topic": "https://ntfy.sh/my-codetta", "token": "tk_secret123",
                                            "link": "http://homeserver:8111", "kinds": ["inbox", "problem"]}).json()
    assert out["topic"] == "my-codetta" and out["url"] == "" and out["has_token"] and "tk_secret123" not in json.dumps(out)
    assert oct((config / "push.json").stat().st_mode & 0o777) == "0o600"
    assert c.post("/api/push/test").status_code == 200
    url, headers, payload = fake.sent[-1]
    assert url == "https://ntfy.sh" and payload["topic"] == "my-codetta" and payload["click"] == "http://homeserver:8111"
    assert headers["Authorization"] == "Bearer tk_secret123"
    app.state.notices.add("inbox", "“Rumours” is ready to file", "Open the inbox to file it.")
    app.state.notices.add("soulseek", "A download is ready", "")  # not chosen
    assert wait_for(lambda: len(fake.sent) == 2)
    time.sleep(0.2)
    assert len(fake.sent) == 2 and fake.sent[-1][2]["title"] == "“Rumours” is ready to file"
    assert fake.sent[-1][2]["message"] == "Open the inbox to file it."


def test_gotify_and_webhooks(env):
    c, fake, app, _ = env
    c.put("/api/connections", json={"enabled": {"push": True}})
    assert c.put("/api/push/settings", json={"service": "gotify", "url": "http://gotify:8080/"}).json()["configured"] is False
    c.put("/api/push/settings", json={"service": "gotify", "url": "http://gotify:8080/", "token": "AbCdEf123"})
    c.post("/api/push/test")
    url, headers, payload = fake.sent[-1]
    assert url == "http://gotify:8080/message" and headers["X-Gotify-Key"] == "AbCdEf123" and payload["priority"] == 5
    hook = "https://discord.com/api/webhooks/123/very-secret-part"
    out = c.put("/api/push/settings", json={"service": "webhook", "url": hook}).json()
    assert out["webhook_site"] == "discord.com" and "very-secret" not in json.dumps(out) and not out["has_token"]
    c.put("/api/push/settings", json={"service": "webhook", "url": ""})  # left empty: the saved address stays
    c.post("/api/push/test")
    url, _, payload = fake.sent[-1]
    assert url == hook and payload["content"].startswith("Codetta is connected") and payload["source"] == "codetta"


def test_a_problem_is_urgent_and_a_failing_service_says_so_once(env):
    c, fake, app, _ = env
    c.put("/api/connections", json={"enabled": {"push": True}})
    c.put("/api/push/settings", json={"service": "ntfy", "topic": "my-codetta"})
    app.state.notices.problem("lidarr", "Lidarr isn't picking up your edits", "Couldn't reach it.")
    assert wait_for(lambda: fake.sent and fake.sent[-1][2]["priority"] == 4)
    fake.down = True
    app.state.notices.add("inbox", "One", "")
    app.state.notices.add("inbox", "Two", "")
    assert wait_for(lambda: any(n["title"] == "Notifications aren't reaching your phone" for n in c.get("/api/notifications").json()["items"]))
    time.sleep(0.2)
    assert sum(n["title"] == "Notifications aren't reaching your phone" for n in c.get("/api/notifications").json()["items"]) == 1
    assert c.post("/api/push/test").status_code == 502
    assert "connection refused" in c.get("/api/push").json()["last"]["error"]


def test_bad_settings_are_refused(env):
    c, _, _, _ = env
    assert c.put("/api/push/settings", json={"service": "ntfy", "topic": "has spaces"}).status_code == 422
    assert c.put("/api/push/settings", json={"service": "gotify", "url": "ftp://x"}).status_code == 422
    assert c.put("/api/push/settings", json={"service": "gotify", "url": "http://u:p@gotify"}).status_code == 422
    assert c.put("/api/push/settings", json={"service": "ntfy", "topic": "ok", "token": "two words"}).status_code == 422
