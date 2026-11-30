"""WoW Forever auction houses from the Blizzard Game Data API.

Forever has no realms in the API. Auction houses hang off "rulesets":

    GET /data/wow/ruleset/index                          namespace dynamic-forever-{region}
    GET /data/wow/ruleset/{ruleset}/auctions/index       list of houses (follow key.href)
    GET /data/wow/ruleset/{ruleset}/auctions/{house}     {id, name, auctions?: [...]}
    GET /data/wow/ruleset/{ruleset}/auctions/{house}/commodities   {auctions: [...]}

These endpoints are undocumented (community findings, Nov 2026). Every ruleset
returns the same houses, so we read one ruleset per region. Each house is one
faction's AH (Alliance / Horde / Blackwater, which we store as Neutral); houses
whose names differ only by faction are filed under one realm.

Classic Era realms (Doomhowl, Whitemane...) are not in the API; those still come
from the addon.

Credentials: a client-credentials token from a Battle.net developer app,
BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET (falls back to the BATTLENET_* pair
used for sign-in, since one app can do both).
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Callable, Iterator

import httpx

TOKEN_URL = "https://oauth.battle.net/token"
REGIONS = ("us", "eu", "kr", "tw")
DEFAULT_RULESET = 2           # "Normal"; any valid ruleset returns the same houses
FLAVOR_INTERFACE = 16001      # makes derive_flavor() file these realms as "forever"

TIME_LEFT = {"SHORT": 1, "MEDIUM": 2, "LONG": 3, "VERY_LONG": 4}
_FACTION_WORDS = {"alliance": "Alliance", "horde": "Horde",
                  "blackwater": "Neutral", "neutral": "Neutral", "goblin": "Neutral"}


class BlizzardError(RuntimeError):
    pass


def credentials() -> tuple[str, str] | None:
    for prefix in ("BLIZZARD", "BATTLENET"):
        cid, secret = os.getenv(f"{prefix}_CLIENT_ID"), os.getenv(f"{prefix}_CLIENT_SECRET")
        if cid and secret:
            return cid, secret
    return None


@dataclass
class House:
    region: str
    id: int
    name: str
    href: str

    @property
    def faction(self) -> str | None:
        words = re.findall(r"[a-z]+", self.name.lower())
        return next((_FACTION_WORDS[w] for w in words if w in _FACTION_WORDS), None)

    @property
    def market(self) -> str:
        """Realm name for this house: its name without faction / filler words.
        Houses of one market differ only by faction, so they share this."""
        drop = set(_FACTION_WORDS) | {"auction", "house", "auctions", "ah"}
        words = [w for w in re.split(r"[\s\-_:()]+", self.name) if w and w.lower() not in drop]
        return " ".join(words) or f"House {self.id}"


class Client:
    def __init__(self, region: str, client_id: str, client_secret: str,
                 http: httpx.Client | None = None, ruleset: int = DEFAULT_RULESET):
        region = region.lower()
        if region not in REGIONS:
            raise ValueError(f"region must be one of {REGIONS}")
        self.region, self.ruleset = region, ruleset
        self.base = f"https://{region}.api.blizzard.com"
        self.http = http or httpx.Client(timeout=120, headers={"Accept-Encoding": "gzip"})
        self._auth = (client_id, client_secret)
        self._token: str | None = None

    def token(self) -> str:
        if self._token is None:
            r = self.http.post(TOKEN_URL, data={"grant_type": "client_credentials"}, auth=self._auth)
            if r.status_code != 200:
                raise BlizzardError(f"token request failed: HTTP {r.status_code}")
            self._token = r.json()["access_token"]
        return self._token

    def get(self, url: str, namespace: str = "dynamic", if_modified_since: int | None = None) -> httpx.Response:
        if not url.startswith("http"):
            url = self.base + url
        headers = {"Authorization": f"Bearer {self.token()}",
                   "Battlenet-Namespace": f"{namespace}-forever-{self.region}"}
        if if_modified_since:
            headers["If-Modified-Since"] = time.strftime("%a, %d %b %Y %H:%M:%S GMT",
                                                         time.gmtime(if_modified_since))
        # The namespace header wins over any ?namespace= in followed hrefs.
        url = re.sub(r"([?&])namespace=[^&]*&?", r"\1", url).rstrip("?&")
        for attempt in range(4):
            r = self.http.get(url, headers=headers)
            if r.status_code not in (429, 500, 502, 503, 504):
                return r
            time.sleep(2 ** attempt)
        return r

    def houses(self) -> list[House]:
        r = self.get(f"/data/wow/ruleset/{self.ruleset}/auctions/index")
        if r.status_code != 200:
            raise BlizzardError(f"house index: HTTP {r.status_code}")
        out = []
        for h in r.json().get("auctions") or r.json().get("auction_houses") or []:
            href = (h.get("key") or {}).get("href") or f"/data/wow/ruleset/{self.ruleset}/auctions/{h['id']}"
            name = h.get("name")
            if isinstance(name, dict):   # localized form: {"en_US": "..."}
                name = name.get("en_US") or next(iter(name.values()), "")
            out.append(House(self.region.upper(), int(h["id"]), str(name or f"House {h['id']}"), href))
        return out

    def snapshot(self, house: House, since: int | None = None) -> tuple[int, list[dict]] | None:
        """(timestamp, raw auctions incl. commodities) for a house, or None if
        it hasn't changed since `since` (an epoch, e.g. our last scan)."""
        r = self.get(house.href, if_modified_since=since)
        if r.status_code == 304:
            return None
        if r.status_code != 200:
            raise BlizzardError(f"{house.name}: HTTP {r.status_code}")
        ts = last_modified(r)
        if since and ts <= since:
            return None
        body = r.json()
        auctions = list(body.get("auctions") or [])
        c_href = (body.get("commodities") or {}).get("href") or house.href.split("?")[0] + "/commodities"
        c = self.get(c_href)
        if c.status_code == 200:
            auctions += c.json().get("auctions") or []
        return ts, auctions


    def item_name(self, item_id: int) -> str | None:
        """English item name, or None (the static Forever namespace is missing
        many Classic items)."""
        r = self.get(f"/data/wow/item/{int(item_id)}?locale=en_US", namespace="static")
        if r.status_code != 200:
            return None
        name = r.json().get("name")
        if isinstance(name, dict):
            name = name.get("en_US")
        return str(name)[:100] if name else None


def last_modified(r: httpx.Response) -> int:
    try:
        return int(parsedate_to_datetime(r.headers["Last-Modified"]).timestamp())
    except (KeyError, TypeError, ValueError):
        return int(time.time())


def to_listing(a: dict) -> dict | None:
    """One API auction -> pipeline listing. Regular auctions carry `buyout` for
    the whole stack; commodities carry a per-unit `unit_price`. Bid-only
    auctions have no buyout and are skipped (no buyout price to learn from)."""
    try:
        item_id = int(a["item"]["id"])
        qty = int(a.get("quantity") or 1)
    except (KeyError, TypeError, ValueError):
        return None
    if qty <= 0:
        return None
    if a.get("unit_price"):
        unit = int(a["unit_price"])
    elif a.get("buyout"):
        unit = -(-int(a["buyout"]) // qty)   # ceil, as the addon does
    else:
        return None
    if unit <= 0:
        return None
    return {"item_id": item_id, "item_name": None, "seller": None, "stack_size": qty,
            "unit_buyout_price": unit, "time_left": TIME_LEFT.get(str(a.get("time_left")), 0)}


def scan_for(house: House, ts: int, auctions: list[dict]) -> dict | None:
    """A pipeline scan dict (see pipeline.ingest_scan) for one house."""
    if house.faction is None:
        return None
    listings = [l for l in map(to_listing, auctions) if l]
    return {
        "realm": {"region": house.region, "name": house.market},
        "client": {"interface": FLAVOR_INTERFACE, "addon_version": "blizzard-api"},
        "faction": house.faction, "zone": None, "scan_timestamp": ts, "listings": listings,
    }


def sync_region(client: Client, last_scan: Callable[[str, str], int | None],
                ingest: Callable[[dict], dict], log: Callable[[str], None] = print) -> Iterator[dict]:
    """Fetch every house in the region and ingest the ones that changed.
    `last_scan(realm_name, faction)` gives our latest scan timestamp."""
    for house in client.houses():
        if house.faction is None:
            log(f"skip {house.region} {house.name!r} (id {house.id}): no faction in its name")
            continue
        snap = client.snapshot(house, since=last_scan(house.market, house.faction))
        if snap is None:
            log(f"{house.region} {house.name}: unchanged")
            continue
        ts, auctions = snap
        if not auctions:
            log(f"{house.region} {house.name}: empty")
            continue
        result = ingest(scan_for(house, ts, auctions))
        log(f"{house.region} {house.name} -> {result.get('realm')} {house.faction}: "
            f"{result.get('listings', 0)} listings, {result.get('sold', 0)} sold"
            + (f" (skipped: {result['skipped']})" if result.get("skipped") else ""))
        yield result
