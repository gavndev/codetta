"""Single sign-on with OpenID Connect: the owner and listeners sign in through their own provider
(Authentik, Authelia, Keycloak, Pocket ID…), new people become listeners, groups decide who gets in."""

import base64
import json
import time
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from codetta.core.oidc import Oidc, OidcConfig, OidcError
from codetta.web.app import Settings, create_app
from codetta.web.common import SESSION_COOKIE

PASSWORD = "correct horse battery"
ISSUER = "https://id.example"


def b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


class FakeProvider:
    """Answers like an OpenID provider: its settings, the token endpoint, and userinfo."""

    def __init__(self):
        self.claims = {}  # what the next ID token says (sub, preferred_username, groups…)
        self.userinfo = None
        self.nonce = ""
        self.calls = []
        self.token_status = 200
        self.issuer = ISSUER
        self.aud = "codetta"
        self.exp_in = 300
        self.scopes = None

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if url.endswith("/.well-known/openid-configuration"):
            return 200, json.dumps({
                "issuer": self.issuer, "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token", "userinfo_endpoint": f"{ISSUER}/userinfo",
                **({"scopes_supported": self.scopes} if self.scopes else {}),
            }).encode()
        if url.endswith("/token"):
            if self.token_status != 200:
                return self.token_status, b'{"error": "invalid_grant", "error_description": "Code expired"}'
            claims = {"iss": ISSUER, "aud": self.aud, "exp": time.time() + self.exp_in, "nonce": self.nonce,
                      "sub": "u-1", **self.claims}
            return 200, json.dumps({"id_token": f"e30.{b64(claims)}.sig", "access_token": "at"}).encode()
        if url.endswith("/userinfo"):
            return 200, json.dumps(self.userinfo or {"sub": "u-1"}).encode()
        return 404, b"{}"


def make(tmp_path, **cfg):
    config = OidcConfig(issuer=ISSUER, client_id="codetta", client_secret="s3cret", name="Authentik", **cfg)
    app = create_app(Settings(music_dir=tmp_path / "music", config_dir=tmp_path / "config", oidc=config))
    (tmp_path / "music").mkdir(exist_ok=True)
    provider = FakeProvider()
    app.state.oidc.http = provider
    return app, provider


@pytest.fixture
def env(tmp_path):
    app, provider = make(tmp_path)
    with TestClient(app) as owner:
        owner.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        yield app, provider, owner


def sso(app, provider, claims, client=None):
    """Go through a whole sign-in; returns (client, the callback's response)."""
    c = client or TestClient(app)
    res = c.get("/api/auth/sso/start", follow_redirects=False)
    assert res.status_code == 303
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query)
    provider.nonce = query["nonce"][0]
    provider.claims = claims
    done = c.get("/api/auth/sso/callback", params={"code": "abc", "state": query["state"][0]}, follow_redirects=False)
    return c, done


def error_of(res) -> str:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query).get("sso_error", [""])[0]


def test_the_sign_in_screen_offers_it(env):
    app, provider, owner = env
    assert TestClient(app).get("/api/auth/status").json()["sso"] == "Authentik"


def test_off_unless_set_up(tmp_path):
    app = create_app(Settings(music_dir=tmp_path, config_dir=tmp_path / "config"))
    with TestClient(app) as c:
        assert c.get("/api/auth/status").json()["sso"] is None
        assert c.get("/api/auth/sso/start", follow_redirects=False).status_code == 404
        assert c.get("/api/auth/sso/callback", follow_redirects=False).status_code == 404


def test_start_sends_you_to_the_provider_with_pkce(env):
    app, provider, _ = env
    res = TestClient(app).get("/api/auth/sso/start", follow_redirects=False)
    url = urllib.parse.urlsplit(res.headers["location"])
    q = urllib.parse.parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/authorize"
    assert q["client_id"] == ["codetta"] and q["response_type"] == ["code"]
    assert q["code_challenge_method"] == ["S256"] and q["code_challenge"][0]
    assert q["redirect_uri"] == ["http://testserver/api/auth/sso/callback"]
    assert q["scope"] == ["openid profile email"]  # no "groups": this provider doesn't list it (Keycloak refuses it)
    cookie = res.headers["set-cookie"]
    assert "codetta_sso=" in cookie and "HttpOnly" in cookie and "Path=/api/auth/sso" in cookie


def test_redirect_address_follows_the_proxy(env):
    app, *_ = env
    res = TestClient(app).get("/api/auth/sso/start", follow_redirects=False,
                              headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "music.home.example"})
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query)
    assert q["redirect_uri"] == ["https://music.home.example/api/auth/sso/callback"]


def test_a_new_person_becomes_a_listener(env):
    app, provider, owner = env
    c, res = sso(app, provider, {"preferred_username": "Alex"})
    assert res.status_code == 303 and res.headers["location"] == "/"
    assert SESSION_COOKIE in res.cookies
    status = c.get("/api/auth/status").json()
    assert status["signed_in"] and status["role"] == "listener" and status["username"] == "Alex"
    assert [p["username"] for p in owner.get("/api/people").json()["people"]] == ["Alex"]
    # The second time it's the same person, not a new one.
    sso(app, provider, {"preferred_username": "alex"})
    assert len(owner.get("/api/people").json()["people"]) == 1
    # The token was swapped with the client secret and the PKCE verifier.
    method, url, headers, body = next(c for c in provider.calls if c[1].endswith("/token"))
    form = urllib.parse.parse_qs(body.decode())
    assert headers["Authorization"].startswith("Basic ") and form["code_verifier"][0] and form["code"] == ["abc"]


def test_the_owner_signs_in_by_name(env):
    app, provider, _ = env
    c, res = sso(app, provider, {"preferred_username": "owner"})
    assert c.get("/api/auth/status").json()["role"] == "owner"


def test_the_admin_group_makes_library_managers_with_their_own_accounts(tmp_path):
    """Everyone in the admin group keeps their own account (their own favourites and history) and
    manages the library; leaving the group makes them a listener again. The owner's name signs in as
    the owner only from inside the group."""
    app, provider = make(tmp_path, admin_group="codetta-admins")
    with TestClient(app) as owner:
        owner.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c, res = sso(app, provider, {"preferred_username": "someone", "groups": ["/codetta-admins"]})
        status = c.get("/api/auth/status").json()
        assert (status["role"], status["username"]) == ("manager", "someone")
        assert [(p["username"], p["manager"]) for p in owner.get("/api/people").json()["people"]] == [("someone", True)]
        c, res = sso(app, provider, {"preferred_username": "someone", "groups": []})  # left the group
        assert c.get("/api/auth/status").json()["role"] == "listener"
        assert owner.get("/api/people").json()["people"][0]["manager"] is False
        c, res = sso(app, provider, {"preferred_username": "owner", "groups": ["codetta-admins"]})
        assert c.get("/api/auth/status").json()["role"] == "owner"
        c2, res = sso(app, provider, {"preferred_username": "owner", "groups": []})
        assert "owner" in error_of(res) and SESSION_COOKIE not in res.cookies
        assert not c2.get("/api/auth/status").json()["signed_in"]


def test_a_group_decides_who_gets_in(tmp_path):
    app, provider = make(tmp_path, group="codetta")
    with TestClient(app) as owner:
        owner.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        c, res = sso(app, provider, {"preferred_username": "stranger", "groups": ["other"]})
        assert "“codetta” group" in error_of(res)
        assert owner.get("/api/people").json()["people"] == []
        # Groups that only the userinfo endpoint sends count too.
        provider.userinfo = {"sub": "u-1", "groups": ["Codetta"]}
        c, res = sso(app, provider, {"preferred_username": "kid"})
        assert c.get("/api/auth/status").json()["username"] == "kid"


def test_new_people_can_be_turned_away(tmp_path):
    app, provider = make(tmp_path, new_people=False)
    with TestClient(app) as owner:
        owner.post("/api/auth/setup", json={"username": "owner", "password": PASSWORD})
        _, res = sso(app, provider, {"preferred_username": "nobody"})
        assert "no one called" in error_of(res)
        owner.post("/api/people", json={"username": "sam", "password": "listener pass 1"})
        c, res = sso(app, provider, {"preferred_username": "sam"})
        assert c.get("/api/auth/status").json()["username"] == "sam"


def test_the_answer_must_come_back_to_the_same_browser(env):
    app, provider, _ = env
    a = TestClient(app)
    res = a.get("/api/auth/sso/start", follow_redirects=False)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query)
    provider.nonce, provider.claims = q["nonce"][0], {"preferred_username": "victim"}
    other = TestClient(app)  # someone else's browser, sent the link
    done = other.get("/api/auth/sso/callback", params={"code": "abc", "state": q["state"][0]}, follow_redirects=False)
    assert "another browser" in error_of(done) and SESSION_COOKIE not in done.cookies


def test_a_state_works_once(env):
    app, provider, _ = env
    c = TestClient(app)
    res = c.get("/api/auth/sso/start", follow_redirects=False)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query)
    provider.nonce, provider.claims = q["nonce"][0], {"preferred_username": "alex"}
    state = q["state"][0]
    assert c.get("/api/auth/sso/callback", params={"code": "abc", "state": state}, follow_redirects=False).headers["location"] == "/"
    c.cookies.set("codetta_sso", state, path="/api/auth/sso")
    again = c.get("/api/auth/sso/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert "already used" in error_of(again)


@pytest.mark.parametrize("change, words", [
    ({"issuer": "https://evil.example"}, "different issuer"),
    ({"aud": "someone-else"}, "different app"),
    ({"exp_in": -3600}, "expired"),
    ({"nonce": "wrong"}, "doesn't belong"),
    ({"token_status": 400}, "Code expired"),
])
def test_bad_tokens_are_refused(env, change, words):
    app, provider, owner = env
    c = TestClient(app)
    res = c.get("/api/auth/sso/start", follow_redirects=False)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query)
    provider.nonce, provider.claims = q["nonce"][0], {"preferred_username": "mallory"}
    for k, v in change.items():
        if k == "issuer":
            provider.claims["iss"] = v  # the token says another issuer than the provider's settings
        else:
            setattr(provider, k, v)
    done = c.get("/api/auth/sso/callback", params={"code": "abc", "state": q["state"][0]}, follow_redirects=False)
    assert words in error_of(done), error_of(done)
    assert SESSION_COOKIE not in done.cookies
    assert owner.get("/api/people").json()["people"] == []


def test_the_provider_saying_no_is_shown(env):
    app, *_ = env
    res = TestClient(app).get("/api/auth/sso/callback", params={"error": "access_denied", "error_description": "You said no"},
                              follow_redirects=False)
    assert error_of(res) == "The sign-in provider said no: You said no"


def test_a_provider_under_another_name_is_refused():
    provider = FakeProvider()
    provider.issuer = "https://other.example"
    oidc = Oidc(OidcConfig(issuer=ISSUER, client_id="codetta", client_secret="x"), http=provider)
    with pytest.raises(OidcError, match="CODETTA_OIDC_ISSUER"):
        oidc.begin("http://x/cb")


def test_settings_from_env():
    env = {"OIDC_ISSUER": "https://auth.example/application/o/codetta/", "OIDC_CLIENT_ID": "abc",
           "OIDC_CLIENT_SECRET": "def", "OIDC_NAME": "Authentik", "OIDC_GROUP": "music", "OIDC_NEW_PEOPLE": "off"}
    cfg = OidcConfig.from_env(env.get)
    assert cfg.issuer == "https://auth.example/application/o/codetta"
    assert (cfg.name, cfg.group, cfg.new_people, cfg.admin_group) == ("Authentik", "music", False, "")
    assert OidcConfig.from_env({}.get) is None


def test_groups_is_asked_for_where_the_provider_offers_it(env):
    app, provider, _ = env
    provider.scopes = ["openid", "profile", "email", "groups"]  # Authelia, Pocket ID
    app.state.oidc._discovery = None
    res = TestClient(app).get("/api/auth/sso/start", follow_redirects=False)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(res.headers["location"]).query)
    assert q["scope"] == ["openid profile email groups"]
