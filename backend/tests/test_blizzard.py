"""WoW Forever: live markets from the Blizzard API, against a faked API."""
from email.utils import formatdate

import httpx
import pytest
from sqlalchemy import select

from ahoracle import blizzard, live
from ahoracle.models import LiveAuctionBook, MarketDaily, ScanLog
from ahoracle.pipeline import ingest_scan

T0 = 1_795_000_000


class FakeBlizzard:
    """Normal ruleset houses 111 (Alliance) / 114 (Horde) / 117 (Blackwater)."""

    def __init__(self):
        self.ts = T0
        self.calls: list[httpx.Request] = []
        self.houses = {
            111: [{"id": 1, "item": {"id": 19019}, "quantity": 1, "buyout": 5000000, "time_left": "VERY_LONG"},
                  {"id": 2, "item": {"id": 19019}, "quantity": 1, "bid": 50, "time_left": "SHORT"}],  # bid only
            114: [{"id": 3, "item": {"id": 19019}, "quantity": 1, "buyout": 7000000, "time_left": "LONG"}],
            117: [],
        }
        self.commodities = {
            111: [{"id": 9, "item": {"id": 12359}, "quantity": 40, "unit_price": 2300, "time_left": "VERY_LONG"},
                  {"id": 10, "item": {"id": 12359}, "quantity": 10, "unit_price": 2500, "time_left": "VERY_LONG"}],
            114: [{"id": 11, "item": {"id": 12359}, "quantity": 5, "unit_price": 2600, "time_left": "LONG"}],
            117: [{"id": 12, "item": {"id": 13468}, "quantity": 1, "unit_price": 97500, "time_left": "MEDIUM"}],
        }

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if req.url.host == "oauth.battle.net":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86399})
        assert req.headers["Battlenet-Namespace"] == "dynamic-forever-us"
        parts = req.url.path.split("/")      # '', data, wow, ruleset, 2, auctions, 111[, commodities]
        assert parts[3:6] == ["ruleset", "2", "auctions"], req.url.path
        hid = int(parts[6])
        if "If-Modified-Since" in req.headers and self.ts <= T0:
            return httpx.Response(304)
        if req.url.path.endswith("/commodities"):
            return httpx.Response(200, json={"auctions": self.commodities[hid]})
        body = {"id": hid, "name": "x"}
        if self.houses[hid]:
            body["auctions"] = self.houses[hid]
        return httpx.Response(200, json=body, headers={"Last-Modified": formatdate(self.ts, usegmt=True)})

    def client(self):
        return blizzard.Client("us", "id", "secret", http=httpx.Client(transport=httpx.MockTransport(self.handler)))


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("BLIZZARD_CLIENT_ID", "id")
    monkeypatch.setenv("BLIZZARD_CLIENT_SECRET", "secret")
    f = FakeBlizzard()
    live._markets.clear()
    live._clients["US"] = f.client()
    yield f
    live._markets.clear()
    live._clients.clear()


NORMAL = live.MarketKey("US", "Normal")


def test_house_map_and_market_names():
    assert live.HOUSES["PvP"] == {"Alliance": 110, "Horde": 113, "Neutral": 116}
    assert NORMAL.name == "Forever Normal" and NORMAL.slug == "forever-normal"
    assert len({m.realm_id for m in live.markets()}) == len(live.markets()) == 8


def test_find_needs_credentials(monkeypatch):
    monkeypatch.delenv("BLIZZARD_CLIENT_ID", raising=False)
    monkeypatch.delenv("BATTLENET_CLIENT_ID", raising=False)
    assert live.find("US", "forever-normal") is None


def test_to_listing():
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 40, "unit_price": 75})["unit_buyout_price"] == 75
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 1, "buyout": 9, "time_left": "VERY_LONG"}) == {
        "item_id": 1, "item_name": None, "seller": None, "stack_size": 1, "unit_buyout_price": 9, "time_left": 4}
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 1, "bid": 5}) is None


def test_market_loads_live_and_counts_sales_between_snapshots(fake):
    m = live.market(NORMAL)
    m.ensure()
    from sqlalchemy.orm import Session
    with Session(m.engine) as s:
        book = sorted((r.faction, r.item_id, r.stack_size, r.unit_buyout_price) for r in s.scalars(select(LiveAuctionBook)))
        assert book == [("Alliance", 12359, 10, 2500), ("Alliance", 12359, 40, 2300), ("Alliance", 19019, 1, 5000000),
                        ("Horde", 12359, 5, 2600), ("Horde", 19019, 1, 7000000), ("Neutral", 13468, 1, 97500)]
        assert {sl.scan_timestamp for sl in s.scalars(select(ScanLog))} == {T0}

    # Unchanged: a recheck sends If-Modified-Since and downloads nothing.
    n = len(fake.calls)
    for side in m.sides.values():
        side.checked = 0
    m.ensure(["Alliance"])
    assert [c.headers.get("If-Modified-Since") is not None for c in fake.calls[n:]] == [True]

    # New snapshot an hour later: the 40-stack of Thorium is gone well before it could expire.
    fake.ts = T0 + 3600
    fake.commodities[111] = fake.commodities[111][1:]
    m.sides["Alliance"].checked = 0
    m.ensure(["Alliance"])
    with Session(m.engine) as s:
        bar = s.scalar(select(MarketDaily).where(MarketDaily.faction == "Alliance", MarketDaily.item_id == 12359))
        assert (bar.sold_units, bar.supply) == (40, 10)


def test_api_serves_forever_markets_live(fake):
    from fastapi.testclient import TestClient
    from ahoracle.api.main import app
    with TestClient(app) as c:
        realms = [r for r in c.get("/realms").json() if r.get("live")]
        assert {(r["region"], r["slug"]) for r in realms} >= {("US", "forever-normal"), ("EU", "forever-pvp")}
        r = c.get("/auctions", params={"region": "US", "realm": "forever-normal", "faction": "Horde"})
        assert r.status_code == 200 and "s-maxage" in r.headers["cache-control"]
        assert {i["item_id"] for i in r.json()["items"]} == {12359, 19019}
        assert {"Horde"} == set(live.market(NORMAL).sides) - {f for f, s in live.market(NORMAL).sides.items() if not s.ts}
        q = c.get("/v1/market/quotes", params={"region": "US", "realm": "forever-normal", "faction": "Alliance",
                                                "items": "12359"}).json()
        assert q[0]["ask"] == 2300
        # Stored realms get no CDN caching header from this.
        assert "s-maxage" not in c.get("/realms").headers.get("cache-control", "")


def test_forever_addon_scans_are_not_stored(session):
    from conftest import make_scan
    res = ingest_scan(session, make_scan(T0, [(2589, "Bob", 20, 100, 4)], realm="CAMWOWEU4Realm6PvP",
                                         region="EU", interface=16001))
    assert "Blizzard API" in res["skipped"]
    assert session.scalar(select(ScanLog)) is None
