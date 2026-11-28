"""Contributor API keys.

Keys are shown once at creation and stored only as a SHA-256 hash.
"""
from __future__ import annotations

import hashlib
import secrets
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Contributor

KEY_PREFIX = "aho_"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def create_contributor(session: Session, name: str) -> tuple[Contributor, str]:
    """Returns (contributor, plaintext_key). The key cannot be recovered later."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    c = Contributor(name=name, api_key_hash=hash_key(key), created_at=int(time.time()),
                    is_active=True, scans_accepted=0, scans_rejected=0, listings_dropped=0)
    session.add(c)
    session.flush()
    return c, key


def contributor_for_key(session: Session, key: str | None) -> Contributor | None:
    if not key or not key.startswith(KEY_PREFIX):
        return None
    c = session.scalar(select(Contributor).where(Contributor.api_key_hash == hash_key(key)))
    return c if c and c.is_active else None
