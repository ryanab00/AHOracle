"""WoW Forever auction houses from the Blizzard Game Data API.

Forever has no realms in the API. Auction houses hang off "rulesets":

    GET /data/wow/ruleset/index                          namespace dynamic-forever-{region}
    GET /data/wow/ruleset/{ruleset}/auctions/index       list of houses (follow key.href)
    GET /data/wow/ruleset/{ruleset}/auctions/{house}     {id, name, auctions?: [...]}
    GET /data/wow/ruleset/{ruleset}/auctions/{house}/commodities   {auctions: [...]}

These endpoints are undocumented (community findings, Nov 2026). Forever has no
realms: each region runs one megaserver per ruleset (Normal, PvP, RP, RP-PvP),
each with its own Alliance / Horde / Blackwater houses (Blackwater is stored as
Neutral). A market is filed as the realm "Forever <ruleset>".

Which house belongs to which ruleset: if each ruleset's house index lists its
own houses, that decides it. Early reports say every ruleset returns the same
15 houses, in which case the house's name has to say its ruleset; houses we
can't place are skipped (and shown by `cli.py forever --list`) rather than
mixing two megaservers' prices.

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

from .realms import FOREVER_MARKET, canonical_ruleset

TOKEN_URL = "https://oauth.battle.net/token"
REGIONS = ("us", "eu", "kr", "tw")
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
    ruleset: str | None = None     # canonical: Normal / PvP / RP / RP-PvP

    @property
    def faction(self) -> str | None:
        words = re.findall(r"[a-z]+", self.name.lower())
        return next((_FACTION_WORDS[w] for w in words if w in _FACTION_WORDS), None)

    @property
    def market(self) -> str | None:
        """Realm name for this house's megaserver, or None if its ruleset is unknown."""
        return f"{FOREVER_MARKET} {self.ruleset}" if self.ruleset else None


class Client:
    def __init__(self, region: str, client_id: str, client_secret: str,
                 http: httpx.Client | None = None):
        region = region.lower()
        if region not in REGIONS:
            raise ValueError(f"region must be one of {REGIONS}")
        self.region = region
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

    def _list(self, path: str) -> list[dict]:
        r = self.get(path)
        if r.status_code != 200:
            raise BlizzardError(f"{path}: HTTP {r.status_code}")
        body = r.json()
        return next((v for v in body.values() if isinstance(v, list)), [])

    def rulesets(self) -> list[tuple[int, str]]:
        """[(ruleset id, name)] for the region, e.g. (1, 'PvP')."""
        return [(int(x["id"]), _text(x.get("name")) or str(x["id"]))
                for x in self._list("/data/wow/ruleset/index") if "id" in x]

    def ruleset_houses(self, ruleset_id: int) -> list[House]:
        out = []
        for h in self._list(f"/data/wow/ruleset/{ruleset_id}/auctions/index"):
            href = (h.get("key") or {}).get("href") or f"/data/wow/ruleset/{ruleset_id}/auctions/{h['id']}"
            out.append(House(self.region.upper(), int(h["id"]), _text(h.get("name")) or f"House {h['id']}", href))
        return out

    def houses(self) -> list[House]:
        """Every house in the region, each tagged with its ruleset when we can tell."""
        per_ruleset = {rid: (canonical_ruleset(name), self.ruleset_houses(rid))
                       for rid, name in self.rulesets()}
        seen_in: dict[int, set] = {}
        houses: dict[int, House] = {}
        for rid, (ruleset, hs) in per_ruleset.items():
            for h in hs:
                seen_in.setdefault(h.id, set()).add(ruleset)
                houses.setdefault(h.id, h)
        for h in houses.values():
            # Listed under one ruleset only: that's its megaserver. Listed under
            # several (the reported behaviour): only its name can say.
            only = seen_in[h.id]
            h.ruleset = next(iter(only)) if len(only) == 1 and None not in only else canonical_ruleset(h.name)
        return sorted(houses.values(), key=lambda h: h.id)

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


def _text(v) -> str:
    """Names come as a string, or localized as {"en_US": "..."}."""
    if isinstance(v, dict):
        v = v.get("en_US") or next(iter(v.values()), "")
    return str(v or "")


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
    """Fetch the region's houses and ingest each market+faction that changed.
    `last_scan(realm_name, faction)` gives our latest scan timestamp."""
    groups: dict[tuple[str, str], list[House]] = {}
    for house in client.houses():
        if house.faction is None or house.market is None:
            why = "faction" if house.faction is None else "ruleset"
            log(f"skip {house.region} {house.name!r} (id {house.id}): can't tell its {why}")
        else:
            groups.setdefault((house.market, house.faction), []).append(house)

    for (market, faction), houses in groups.items():
        since = last_scan(market, faction)
        label = f"{client.region.upper()} {market} {faction}"
        snaps = {h.id: client.snapshot(h, since=since) for h in houses}
        if all(v is None for v in snaps.values()):
            log(f"{label}: unchanged")
            continue
        # Something changed: the market is all of its houses, so fetch the rest in full.
        for h in houses:
            if snaps[h.id] is None:
                snaps[h.id] = client.snapshot(h)
        got = [v for v in snaps.values() if v]
        auctions = [a for _, a in got for a in a]
        if len(houses) > 1:
            log(f"{label}: merging houses {', '.join(f'{h.id} {h.name!r}' for h in houses)}")
        if not auctions:
            log(f"{label}: empty")
            continue
        result = ingest(scan_for(houses[0], max(ts for ts, _ in got), auctions))
        log(f"{label}: {result.get('listings', 0)} listings, {result.get('sold', 0)} sold"
            + (f" (skipped: {result['skipped']})" if result.get("skipped") else ""))
        yield result
