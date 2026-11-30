"""WoW Forever import from the Blizzard API, against a faked API."""
from email.utils import formatdate

import httpx
from sqlalchemy import select

from ahoracle import blizzard
from ahoracle.models import DimRealm, LiveAuctionBook, ScanLog
from ahoracle.pipeline import ingest_scan

T0 = 1_795_000_000

HOUSES = {
    110: "Alliance", 113: "Horde", 116: "Blackwater",
    111: "Alliance Auction House",     # same market + faction as 110: merged
    112: "Empty Alliance",             # its own (empty) market, "Forever Empty"
}
AUCTIONS = {
    110: [{"id": 1, "item": {"id": 2589}, "quantity": 20, "buyout": 2001, "time_left": "VERY_LONG"},
          {"id": 2, "item": {"id": 2589}, "quantity": 1, "bid": 50, "time_left": "SHORT"}],  # bid only
    111: [{"id": 5, "item": {"id": 2589}, "quantity": 1, "buyout": 90, "time_left": "LONG"}],
    113: [{"id": 3, "item": {"id": 12359}, "quantity": 5, "buyout": 5000, "time_left": "LONG"}],
    116: [{"id": 4, "item": {"id": 4306}, "quantity": 1, "buyout": 300, "time_left": "MEDIUM"}],
}
COMMODITIES = {110: [{"id": 9, "item": {"id": 2770}, "quantity": 40, "unit_price": 75, "time_left": "LONG"}]}


def fake_api(modified=T0, calls=None):
    calls = calls if calls is not None else []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.host == "oauth.battle.net":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86399})
        assert req.headers["Authorization"] == "Bearer t"
        assert req.headers["Battlenet-Namespace"].endswith("-forever-us")
        path = req.url.path
        if path == "/data/wow/ruleset/2/auctions/index":
            return httpx.Response(200, json={"auctions": [
                {"id": i, "name": n, "key": {"href": f"https://us.api.blizzard.com/data/wow/ruleset/2/auctions/{i}?namespace=dynamic-forever-us"}}
                for i, n in HOUSES.items()]})
        parts = path.rstrip("/").split("/")
        if path.startswith("/data/wow/ruleset/2/auctions/"):
            hid = int(parts[6])
            if "If-Modified-Since" in req.headers:
                return httpx.Response(304)
            if path.endswith("/commodities"):
                return httpx.Response(200, json={"auctions": COMMODITIES.get(hid, [])})
            body = {"id": hid, "name": HOUSES[hid]}
            if hid in AUCTIONS:
                body["auctions"] = AUCTIONS[hid]
            return httpx.Response(200, json=body, headers={"Last-Modified": formatdate(modified, usegmt=True)})
        if path == "/data/wow/item/2589":
            return httpx.Response(200, json={"id": 2589, "name": "Linen Cloth"})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def run(session, http):
    client = blizzard.Client("us", "id", "secret", http=http)

    def last_scan(name, faction):
        realm = session.scalar(select(DimRealm).where(DimRealm.name == name))
        return realm and session.scalar(select(ScanLog.scan_timestamp).where(
            ScanLog.realm_id == realm.realm_id, ScanLog.faction == faction))

    return list(blizzard.sync_region(client, last_scan, lambda s: ingest_scan(session, s), log=lambda m: None))


def test_house_names_split_into_market_and_faction():
    h = blizzard.House("US", 116, "Blackwater Auction House", "")
    assert (h.market, h.faction) == ("Forever", "Neutral")
    assert blizzard.House("US", 1, "PvP Alliance", "").market == "Forever PvP"
    assert blizzard.House("US", 1, "Mystery", "").faction is None


def test_to_listing_prices_per_unit():
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 20, "buyout": 2001})["unit_buyout_price"] == 101
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 40, "unit_price": 75})["unit_buyout_price"] == 75
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 1, "bid": 5}) is None
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 1, "buyout": 9,
                                "time_left": "VERY_LONG"})["time_left"] == 4


def test_sync_files_houses_as_forever_realm(session):
    results = run(session, fake_api())
    assert len(results) == 3                       # the empty house is skipped
    realm = session.scalar(select(DimRealm))
    assert (realm.region, realm.name, realm.flavor) == ("US", "Forever", "forever")
    rows = {(r.faction, r.item_id): r for r in session.scalars(select(LiveAuctionBook))}
    assert set(rows) == {("Alliance", 2589), ("Alliance", 2770), ("Horde", 12359), ("Neutral", 4306)}
    alliance_linen = sorted(r.unit_buyout_price for r in session.scalars(select(LiveAuctionBook))
                            if r.faction == "Alliance" and r.item_id == 2589)
    assert alliance_linen == [90, 101]          # both Alliance houses, one market
    assert rows[("Alliance", 2770)].stack_size == 40
    assert {s.scan_timestamp for s in session.scalars(select(ScanLog))} == {T0}


def test_unchanged_houses_are_not_refetched(session):
    run(session, fake_api())
    session.commit()
    calls = []
    assert run(session, fake_api(calls=calls)) == []
    # Houses we hold a scan for send If-Modified-Since, so no commodity download.
    # (The empty house has no scan, so it is checked in full each time.)
    assert [c.url.path for c in calls if c.url.path.endswith("/commodities")] == [
        "/data/wow/ruleset/2/auctions/112/commodities"]


def test_item_name_lookup():
    client = blizzard.Client("us", "id", "secret", http=fake_api())
    assert client.item_name(2589) == "Linen Cloth"
    assert client.item_name(720) is None


def test_forever_addon_scans_join_the_megaserver(session):
    # A Forever client reports its shard; the API import uses "Forever". Same market.
    from conftest import make_scan
    scan = make_scan(T0, [(2589, "Bob", 20, 100, 4)], faction="Alliance",
                     realm="CAMWOWEU4Realm6PvP", region="EU", interface=16001)
    scan["realm"]["connected"] = ["CAMWOWEU4Realm7PvE"]
    ingest_scan(session, scan)
    realms = list(session.scalars(select(DimRealm)))
    assert [(r.region, r.name, r.flavor) for r in realms] == [("EU", "Forever", "forever")]
