"""Sign-in and upload keys.

GET  /v1/auth/config                  which sign-in services are on; whether keyless uploads are allowed
GET  /v1/auth/{provider}/login        redirect to Discord / Battle.net (?nonce=&next=)
GET  /v1/auth/{provider}/callback     back from the provider: issue a key, redirect to the site
GET  /v1/me                           the signed-in contributor (X-API-Key)
POST /v1/me/keys                      a new key for the watcher
POST /v1/auth/logout                  revoke the key in X-API-Key

The site gets its key in the URL fragment (`#aho_key=...&nonce=...`), which
browsers never send to a server, and removes it from the address bar at once.
"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import oauth
from ..auth import contributor_for_key, issue_key, revoke_key, signed_in_contributor
from ..models import Contributor, ContributorKey
from .deps import get_db

router = APIRouter(prefix="/v1", tags=["auth"])

NONCE = re.compile(r"^[A-Za-z0-9_\-]{16,64}$")


def _provider(name: str) -> oauth.Provider:
    p = oauth.PROVIDERS.get(name)
    if p is None or not p.enabled:
        raise HTTPException(404, f"Sign-in with {name!r} isn't set up on this server.")
    return p


def _back_to_site(next_path: str, **fragment) -> RedirectResponse:
    return RedirectResponse(f"{oauth.site_url()}{oauth.safe_next(next_path)}#{urlencode(fragment)}", 302)


def require_contributor(x_api_key: str | None = Header(default=None), db: Session = Depends(get_db)) -> Contributor:
    c = contributor_for_key(db, x_api_key)
    if c is None:
        raise HTTPException(401, "Sign in first (missing or invalid X-API-Key).")
    return c


@router.get("/auth/config")
def auth_config():
    return {"providers": [{"key": p.key, "label": p.label} for p in oauth.enabled_providers()],
            "keyless_uploads": oauth.keyless_uploads_allowed()}


@router.get("/auth/{provider}/login")
def login(provider: str, nonce: str = Query(...), next: str = Query("/upload")):
    p = _provider(provider)
    if not NONCE.match(nonce):
        raise HTTPException(400, "nonce must be 16-64 URL-safe characters")
    state = oauth.make_state(p.key, nonce, oauth.safe_next(next))
    return RedirectResponse(p.authorize(oauth.redirect_uri(p), state), 302)


@router.get("/auth/{provider}/callback")
def callback(provider: str, state: str = Query(""), code: str = Query(""), error: str = Query(""),
             db: Session = Depends(get_db)):
    p = _provider(provider)
    try:
        st = oauth.read_state(state, p.key)
    except oauth.OAuthError as e:
        return _back_to_site("/upload", auth_error=str(e))
    if error or not code:   # the user pressed Cancel on the provider's page
        return _back_to_site(st["nx"], auth_error="Sign-in was cancelled.")
    try:
        external_id, name = p.identity(code, oauth.redirect_uri(p))
    except oauth.OAuthError as e:
        return _back_to_site(st["nx"], auth_error=str(e))
    except Exception:
        return _back_to_site(st["nx"], auth_error=f"Couldn't reach {p.label}. Please try again.")

    c = signed_in_contributor(db, p.key, external_id, name)
    if not c.is_active:
        db.commit()
        return _back_to_site(st["nx"], auth_error="This account can't upload data.")
    key = issue_key(db, c, "web")
    db.commit()
    return _back_to_site(st["nx"], aho_key=key, nonce=st["n"], name=c.name)


def _me(db: Session, c: Contributor) -> dict:
    keys = db.scalars(select(ContributorKey).where(ContributorKey.contributor_id == c.contributor_id)
                      .order_by(ContributorKey.created_at)).all()
    return {"name": c.name, "provider": c.auth_provider, "scans_accepted": c.scans_accepted,
            "scans_rejected": c.scans_rejected, "listings_dropped": c.listings_dropped,
            "keys": [{"label": k.label, "created_at": k.created_at} for k in keys]}


@router.get("/me")
def me(c: Contributor = Depends(require_contributor), db: Session = Depends(get_db)):
    return _me(db, c)


class NewKeyIn(BaseModel):
    label: str = Field(default="watcher", pattern=r"^(watcher)$")


@router.post("/me/keys")
def new_key(body: NewKeyIn = NewKeyIn(), c: Contributor = Depends(require_contributor),
            db: Session = Depends(get_db)):
    key = issue_key(db, c, body.label)
    db.commit()
    return {"key": key, "label": body.label}


@router.post("/auth/logout")
def logout(x_api_key: str | None = Header(default=None), db: Session = Depends(get_db)):
    revoked = bool(x_api_key) and revoke_key(db, x_api_key)
    db.commit()
    return {"revoked": revoked}
