"""Contributor API keys.

Keys are shown once at creation and stored only as a SHA-256 hash. Two kinds:
  - the key on `contributors.api_key_hash`, made with `cli.py create-key`
  - `contributor_keys` rows, issued to accounts that sign in with Discord or
    Battle.net (one per browser sign-in, plus keys made for the watcher)
"""
from __future__ import annotations

import hashlib
import secrets
import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Contributor, ContributorKey

KEY_PREFIX = "aho_"
MAX_KEYS_PER_LABEL = 10   # oldest keys of a label are revoked beyond this


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def _new_contributor(name: str, **extra) -> Contributor:
    # The placeholder hash is not hex, so no key can match it: signed-in
    # accounts authenticate through contributor_keys instead.
    return Contributor(name=name[:64], api_key_hash=extra.pop("api_key_hash", "!" + secrets.token_hex(16)),
                       created_at=int(time.time()), is_active=True,
                       scans_accepted=0, scans_rejected=0, listings_dropped=0, **extra)


def create_contributor(session: Session, name: str) -> tuple[Contributor, str]:
    """Returns (contributor, plaintext_key). The key cannot be recovered later."""
    key = _new_key()
    c = _new_contributor(name, api_key_hash=hash_key(key))
    session.add(c)
    session.flush()
    return c, key


def contributor_for_key(session: Session, key: str | None) -> Contributor | None:
    if not key or not key.startswith(KEY_PREFIX):
        return None
    h = hash_key(key)
    c = session.scalar(select(Contributor).where(Contributor.api_key_hash == h))
    if c is None:
        row = session.get(ContributorKey, h)
        c = session.get(Contributor, row.contributor_id) if row else None
    return c if c and c.is_active else None


def signed_in_contributor(session: Session, provider: str, external_id: str, name: str) -> Contributor:
    """The account for this Discord / Battle.net user, created on first sign-in.
    The display name follows the provider's current name."""
    c = session.scalar(select(Contributor).where(Contributor.auth_provider == provider,
                                                 Contributor.external_id == external_id))
    if c is None:
        c = _new_contributor(name, auth_provider=provider, external_id=external_id)
        session.add(c)
        session.flush()
    elif name and c.name != name[:64]:
        c.name = name[:64]
    return c


def issue_key(session: Session, contributor: Contributor, label: str) -> str:
    """A new upload key for this contributor; plaintext is returned once."""
    key = _new_key()
    session.add(ContributorKey(key_hash=hash_key(key), contributor_id=contributor.contributor_id,
                               label=label, created_at=int(time.time())))
    session.flush()
    stale = session.scalars(
        select(ContributorKey.key_hash)
        .where(ContributorKey.contributor_id == contributor.contributor_id, ContributorKey.label == label)
        .order_by(ContributorKey.created_at.desc(), ContributorKey.key_hash)
        .offset(MAX_KEYS_PER_LABEL)
    ).all()
    if stale:
        session.execute(delete(ContributorKey).where(ContributorKey.key_hash.in_(stale)))
    return key


def revoke_key(session: Session, key: str) -> bool:
    return bool(session.execute(delete(ContributorKey).where(ContributorKey.key_hash == hash_key(key))).rowcount)


def revoke_all_keys(session: Session, contributor: Contributor) -> int:
    return session.execute(
        delete(ContributorKey).where(ContributorKey.contributor_id == contributor.contributor_id)).rowcount
