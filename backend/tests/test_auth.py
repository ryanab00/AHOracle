"""Sign in with Discord / Battle.net, upload keys, bans, keyless-upload policy."""
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ahoracle import oauth
from ahoracle.api.deps import engine
from ahoracle.api.main import app
from ahoracle.auth import contributor_for_key
from ahoracle.models import Contributor
from conftest import make_scan

NONCE = "n" * 24


@pytest.fixture
def discord(monkeypatch):
    """Discord configured, its API faked. Yields the profile it returns."""
    monkeypatch.setenv("DISCORD_CLIENT_ID", "cid")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "csecret")
    for v in ("BATTLENET_CLIENT_ID", "BATTLENET_CLIENT_SECRET", "AHORACLE_KEYLESS_UPLOADS", "AHORACLE_AUTH_SECRET"):
        monkeypatch.delenv(v, raising=False)
    profile = {"id": "80351110224678912", "username": "nelly", "global_name": "Nelly"}
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/oauth2/token":
            form = parse_qs(req.content.decode())
            seen["token_form"] = form
            if form["code"] != ["good"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
        if req.url.path == "/api/users/@me":
            assert req.headers["authorization"] == "Bearer tok"
            return httpx.Response(200, json=profile)
        return httpx.Response(404)

    monkeypatch.setattr(oauth, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    yield profile, seen


def _sign_in(c: TestClient, code="good") -> dict:
    r = c.get("/v1/auth/discord/login", params={"nonce": NONCE, "next": "/upload"}, follow_redirects=False)
    assert r.status_code == 302
    auth = urlparse(r.headers["location"])
    q = parse_qs(auth.query)
    assert auth.netloc == "discord.com" and q["scope"] == ["identify"] and q["client_id"] == ["cid"]
    assert q["redirect_uri"][0].endswith("/v1/auth/discord/callback")
    r = c.get("/v1/auth/discord/callback", params={"state": q["state"][0], "code": code}, follow_redirects=False)
    assert r.status_code == 302
    back = urlparse(r.headers["location"])
    assert back.path == "/upload"
    return {k: v[0] for k, v in parse_qs(back.fragment).items()}


def test_config_reports_providers_and_keyless_policy(discord, monkeypatch):
    with TestClient(app) as c:
        cfg = c.get("/v1/auth/config").json()
        assert cfg == {"providers": [{"key": "discord", "label": "Discord"}], "keyless_uploads": False}
        monkeypatch.setenv("AHORACLE_KEYLESS_UPLOADS", "on")
        assert c.get("/v1/auth/config").json()["keyless_uploads"] is True
        monkeypatch.delenv("DISCORD_CLIENT_ID")
        monkeypatch.delenv("AHORACLE_KEYLESS_UPLOADS")
        assert c.get("/v1/auth/config").json() == {"providers": [], "keyless_uploads": True}
        assert c.get("/v1/auth/discord/login", params={"nonce": NONCE}, follow_redirects=False).status_code == 404


def test_sign_in_issues_key_that_uploads(discord):
    profile, seen = discord
    with TestClient(app) as c:
        frag = _sign_in(c)
        assert frag["nonce"] == NONCE and frag["name"] == "Nelly" and frag["aho_key"].startswith("aho_")
        assert seen["token_form"]["grant_type"] == ["authorization_code"]
        key = frag["aho_key"]

        # Keyless uploads are refused now that sign-in exists...
        body = {"scans": [make_scan(int(time.time()) - 60, [(13463, "A", 20, 100, 4)], realm="Signedin")]}
        r = c.post("/v1/ingest", json=body)
        assert r.status_code == 401 and "sign in" in r.json()["detail"].lower()
        # ...and the key works.
        r = c.post("/v1/ingest", json=body, headers={"X-API-Key": key})
        assert r.status_code == 200 and r.json()["contributor"] == "Nelly"

        me = c.get("/v1/me", headers={"X-API-Key": key}).json()
        assert me["provider"] == "discord" and me["scans_accepted"] == 1
        assert [k["label"] for k in me["keys"]] == ["web"]

        # Signing in again (new browser, new name) is the same account.
        profile["global_name"] = "Nelly2"
        key2 = _sign_in(c)["aho_key"]
        me2 = c.get("/v1/me", headers={"X-API-Key": key2}).json()
        assert me2["name"] == "Nelly2" and me2["scans_accepted"] == 1 and len(me2["keys"]) == 2


def test_watcher_key_logout_and_ban(discord):
    with TestClient(app) as c:
        key = _sign_in(c)["aho_key"]
        assert c.post("/v1/me/keys", headers={"X-API-Key": "aho_bad"}).status_code == 401
        wkey = c.post("/v1/me/keys", json={"label": "watcher"}, headers={"X-API-Key": key}).json()["key"]
        assert c.post("/v1/me/keys", json={"label": "admin"}, headers={"X-API-Key": key}).status_code == 422

        assert c.post("/v1/auth/logout", headers={"X-API-Key": key}).json() == {"revoked": True}
        assert c.get("/v1/me", headers={"X-API-Key": key}).status_code == 401
        assert c.get("/v1/me", headers={"X-API-Key": wkey}).status_code == 200   # other keys survive

        with Session(engine) as s:
            cid = contributor_for_key(s, wkey).contributor_id
            s.get(Contributor, cid).is_active = False
            s.commit()
        assert c.get("/v1/me", headers={"X-API-Key": wkey}).status_code == 401
        assert _sign_in(c)["auth_error"] == "This account can't upload data."   # bans survive signing in again


def test_bad_state_cancel_and_provider_errors(discord):
    with TestClient(app) as c:
        def back(params):
            r = c.get("/v1/auth/discord/callback", params=params, follow_redirects=False)
            return parse_qs(urlparse(r.headers["location"]).fragment)

        assert "invalid" in back({"state": "x.y", "code": "good"})["auth_error"][0]
        forged = oauth.make_state("discord", NONCE, "/upload").split(".")[0] + ".AAAA"
        assert "invalid" in back({"state": forged, "code": "good"})["auth_error"][0]
        expired = oauth.make_state("discord", NONCE, "/upload", now=time.time() - 3600)
        assert "too long" in back({"state": expired, "code": "good"})["auth_error"][0]
        other = oauth.make_state("battlenet", NONCE, "/upload")
        assert "different" in back({"state": other, "code": "good"})["auth_error"][0]

        state = oauth.make_state("discord", NONCE, "/upload")
        assert back({"state": state, "error": "access_denied"})["auth_error"] == ["Sign-in was cancelled."]
        assert "didn't accept" in _sign_in(c, code="bad")["auth_error"]

        assert c.get("/v1/auth/discord/login", params={"nonce": "short"}, follow_redirects=False).status_code == 400


def test_safe_next_stays_on_site():
    assert oauth.safe_next("/upload") == "/upload"
    for bad in (None, "", "https://evil.example", "//evil.example", "/\\evil", "/a#b"):
        assert oauth.safe_next(bad) == "/upload"


def test_battlenet_profile():
    p = oauth.PROVIDERS["battlenet"]
    assert p.parse_profile({"sub": "123", "id": 123, "battletag": "Thrall#1234"}) == ("123", "Thrall#1234")
    with pytest.raises(oauth.OAuthError):
        p.parse_profile({})
