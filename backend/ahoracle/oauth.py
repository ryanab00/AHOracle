"""Sign in with Discord or Battle.net (OAuth 2 authorization code flow).

A provider is enabled when its client id and secret are set:
    DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET
    BATTLENET_CLIENT_ID / BATTLENET_CLIENT_SECRET
Each provider's app must list this redirect URL:
    {AHORACLE_PUBLIC_API}/v1/auth/{discord|battlenet}/callback

The flow keeps no server-side session. The `state` parameter is HMAC-signed
and carries the provider, a nonce the browser made (it checks the nonce when
the key comes back, so nobody can sign a visitor into someone else's account),
the site path to return to, and an expiry.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

STATE_TTL_SECONDS = 600


class OAuthError(Exception):
    """Sign-in failed; the message is safe to show the user."""


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    env: str
    authorize_url: str
    token_url: str
    profile_url: str
    scope: str

    @property
    def client_id(self) -> str:
        return os.getenv(f"{self.env}_CLIENT_ID", "").strip()

    @property
    def client_secret(self) -> str:
        return os.getenv(f"{self.env}_CLIENT_SECRET", "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def authorize(self, redirect_uri: str, state: str) -> str:
        return self.authorize_url + "?" + urlencode({
            "response_type": "code", "client_id": self.client_id, "scope": self.scope,
            "redirect_uri": redirect_uri, "state": state,
        })

    def identity(self, code: str, redirect_uri: str) -> tuple[str, str]:
        """Exchange the code; returns (provider user id, display name)."""
        with http_client() as http:
            tok = http.post(self.token_url, auth=(self.client_id, self.client_secret), data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            }, headers={"Accept": "application/json"})
            if tok.status_code != 200:
                raise OAuthError(f"{self.label} didn't accept the sign-in (HTTP {tok.status_code}).")
            access = tok.json().get("access_token")
            if not access:
                raise OAuthError(f"{self.label} returned no access token.")
            prof = http.get(self.profile_url, headers={"Authorization": f"Bearer {access}"})
            if prof.status_code != 200:
                raise OAuthError(f"Couldn't read your {self.label} profile (HTTP {prof.status_code}).")
            return self.parse_profile(prof.json())

    def parse_profile(self, p: dict) -> tuple[str, str]:
        if self.key == "discord":
            uid, name = p.get("id"), p.get("global_name") or p.get("username")
        else:  # Battle.net userinfo
            uid, name = p.get("id") or p.get("sub"), p.get("battletag")
        if not uid:
            raise OAuthError(f"{self.label} profile had no user id.")
        return str(uid), str(name or f"{self.label} user")


PROVIDERS: dict[str, Provider] = {
    "discord": Provider("discord", "Discord", "DISCORD",
                        "https://discord.com/oauth2/authorize",
                        "https://discord.com/api/oauth2/token",
                        "https://discord.com/api/users/@me", "identify"),
    "battlenet": Provider("battlenet", "Battle.net", "BATTLENET",
                          "https://oauth.battle.net/authorize",
                          "https://oauth.battle.net/token",
                          "https://oauth.battle.net/userinfo", "openid"),
}


def http_client() -> httpx.Client:
    """Overridden in tests."""
    return httpx.Client(timeout=10)


def enabled_providers() -> list[Provider]:
    return [p for p in PROVIDERS.values() if p.enabled]


def keyless_uploads_allowed() -> bool:
    """AHORACLE_KEYLESS_UPLOADS=on/off. Unset: allowed only while no sign-in
    provider is configured (so a fresh server still accepts uploads)."""
    v = os.getenv("AHORACLE_KEYLESS_UPLOADS", "").strip().lower()
    if v in ("on", "1", "true", "yes"):
        return True
    if v in ("off", "0", "false", "no"):
        return False
    return not enabled_providers()


def site_url() -> str:
    return os.getenv("AHORACLE_SITE_URL", "https://ahoracle.vercel.app").rstrip("/")


def api_url() -> str:
    from .config import PUBLIC_API_URL
    return PUBLIC_API_URL.rstrip("/")


def redirect_uri(provider: Provider) -> str:
    return f"{api_url()}/v1/auth/{provider.key}/callback"


def safe_next(path: str | None) -> str:
    """Only paths on our own site, so the key can't be sent anywhere else."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path or "#" in path:
        return "/upload"
    return path[:200]


def _secret() -> bytes:
    s = os.getenv("AHORACLE_AUTH_SECRET", "").strip()
    if not s:  # derive one from the client secrets, so setup needs one fewer variable
        s = "ahoracle-state:" + "|".join(p.client_secret for p in PROVIDERS.values())
    return hashlib.sha256(s.encode()).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def make_state(provider: str, nonce: str, next_path: str, now: float | None = None) -> str:
    body = _b64(json.dumps({"p": provider, "n": nonce, "nx": next_path,
                            "exp": int((now or time.time()) + STATE_TTL_SECONDS)},
                           separators=(",", ":")).encode())
    return body + "." + _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())


def read_state(state: str, provider: str, now: float | None = None) -> dict:
    try:
        body, sig = state.split(".", 1)
        good = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, json.JSONDecodeError):
        raise OAuthError("The sign-in link was invalid. Please try again.")
    if data.get("p") != provider:
        raise OAuthError("The sign-in link was for a different service.")
    if data.get("exp", 0) < (now or time.time()):
        raise OAuthError("The sign-in took too long. Please try again.")
    return data
