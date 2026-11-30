"""WoW Forever import from the Blizzard API, against a faked API."""
from email.utils import formatdate

import httpx
from sqlalchemy import select

from ahoracle import blizzard
from ahoracle.models import DimRealm, LiveAuctionBook, ScanLog
from ahoracle.pipeline import ingest_scan
from ahoracle.realms import canonical_ruleset, forever_market_name

T0 = 1_795_000_000

RULESETS = {1: "PvP", 2: {"en_US": "Normal"}}
# Each ruleset's own houses (the clean case: the index tells us the megaserver).
SPLIT = {1: {110: "Alliance", 113: "Horde"},
         2: {111: "Alliance", 114: "Horde", 116: "Blackwater", 112: "Alliance"}}
# Every ruleset listing every house (the reported behaviour): names must tell.
SHARED_NAMES = {110: "PvP Alliance", 113: "PvP Horde", 111: "Normal Alliance",
                114: "Normal Horde", 116: "Normal Blackwater", 112: "Alliance"}

AUCTIONS = {
    110: [{"id": 1, "item": {"id": 2589}, "quantity": 20, "buyout": 2001, "time_left": "VERY_LONG"},
          {"id": 2, "item": {"id": 2589}, "quantity": 1, "bid": 50, "time_left": "SHORT"}],  # bid only
    111: [{"id": 5, "item": {"id": 2589}, "quantity": 1, "buyout": 90, "time_left": "LONG"}],
    113: [{"id": 3, "item": {"id": 12359}, "quantity": 5, "buyout": 5000, "time_left": "LONG"}],
    114: [{"id": 6, "item": {"id": 12359}, "quantity": 5, "buyout": 4000, "time_left": "LONG"}],
    116: [{"id": 4, "item": {"id": 4306}, "quantity": 1, "buyout": 300, "time_left": "MEDIUM"}],
}
COMMODITIES = {110: [{"id": 9, "item": {"id": 2770}, "quantity": 40, "unit_price": 75, "time_left": "LONG"}]}


def fake_api(shared=False, calls=None):
    calls = calls if calls is not None else []
    names = {hid: n for hs in SPLIT.values() for hid, n in hs.items()}
    if shared:
        names = SHARED_NAMES

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.host == "oauth.battle.net":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86399})
        assert req.headers["Authorization"] == "Bearer t"
        assert req.headers["Battlenet-Namespace"].endswith("-forever-us")
        parts = req.url.path.rstrip("/").split("/")   # '', data, wow, ruleset, {id}, auctions, ...
        if req.url.path == "/data/wow/ruleset/index":
            return httpx.Response(200, json={"rulesets": [{"id": i, "name": n} for i, n in RULESETS.items()]})
        if parts[3:4] == ["ruleset"] and parts[5:7] == ["auctions", "index"]:
            rid = int(parts[4])
            houses = names if shared else SPLIT[rid]
            return httpx.Response(200, json={"auctions": [
                {"id": i, "name": names[i],
                 "key": {"href": f"https://us.api.blizzard.com/data/wow/ruleset/{rid}/auctions/{i}?namespace=dynamic-forever-us"}}
                for i in houses]})
        if parts[3:4] == ["ruleset"] and parts[5:6] == ["auctions"]:
            hid = int(parts[6])
            if "If-Modified-Since" in req.headers:
                return httpx.Response(304)
            if req.url.path.endswith("/commodities"):
                return httpx.Response(200, json={"auctions": COMMODITIES.get(hid, [])})
            body = {"id": hid, "name": names[hid]}
            if hid in AUCTIONS:
                body["auctions"] = AUCTIONS[hid]
            return httpx.Response(200, json=body, headers={"Last-Modified": formatdate(T0, usegmt=True)})
        if req.url.path == "/data/wow/item/2589":
            return httpx.Response(200, json={"id": 2589, "name": "Linen Cloth"})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def run(session, http, log=lambda m: None):
    client = blizzard.Client("us", "id", "secret", http=http)

    def last_scan(name, faction):
        realm = session.scalar(select(DimRealm).where(DimRealm.name == name))
        return realm and session.scalar(select(ScanLog.scan_timestamp).where(
            ScanLog.realm_id == realm.realm_id, ScanLog.faction == faction))

    return list(blizzard.sync_region(client, last_scan, lambda s: ingest_scan(session, s), log=log))


def book(session):
    realms = {r.realm_id: r.name for r in session.scalars(select(DimRealm))}
    return sorted((realms[r.realm_id], r.faction, r.item_id, r.unit_buyout_price)
                  for r in session.scalars(select(LiveAuctionBook)))


def test_ruleset_names():
    assert [canonical_ruleset(n) for n in ("Roleplay PvP", "PvP", "Normal", "PvE", "Roleplay", "Alliance")] == \
        ["RP-PvP", "PvP", "Normal", "Normal", "RP", None]
    assert forever_market_name("CAMWOWEU4Realm6PvP") == "Forever PvP"
    assert forever_market_name("CAMWOWEU4Realm2RPPvP") == "Forever RP-PvP"
    assert forever_market_name("SomeShard") == "Forever"


def test_to_listing_prices_per_unit():
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 20, "buyout": 2001})["unit_buyout_price"] == 101
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 40, "unit_price": 75})["unit_buyout_price"] == 75
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 1, "bid": 5}) is None
    assert blizzard.to_listing({"item": {"id": 1}, "quantity": 1, "buyout": 9,
                                "time_left": "VERY_LONG"})["time_left"] == 4


def test_each_ruleset_is_its_own_market(session):
    results = run(session, fake_api())
    assert len(results) == 5                       # the empty Normal Alliance house adds nothing
    assert {(r.region, r.name, r.flavor) for r in session.scalars(select(DimRealm))} == {
        ("US", "Forever PvP", "forever"), ("US", "Forever Normal", "forever")}
    assert book(session) == [
        ("Forever Normal", "Alliance", 2589, 90),
        ("Forever Normal", "Horde", 12359, 800),
        ("Forever Normal", "Neutral", 4306, 300),
        ("Forever PvP", "Alliance", 2589, 101),    # 2001 for 20, per unit
        ("Forever PvP", "Alliance", 2770, 75),     # commodity
        ("Forever PvP", "Horde", 12359, 1000),
    ]
    assert {s.scan_timestamp for s in session.scalars(select(ScanLog))} == {T0}


def test_shared_index_places_houses_by_name_and_skips_the_rest(session):
    logs = []
    run(session, fake_api(shared=True), log=logs.append)
    assert {r.name for r in session.scalars(select(DimRealm))} == {"Forever PvP", "Forever Normal"}
    assert any("112" in m and "ruleset" in m for m in logs)   # bare "Alliance": can't place it


def test_unchanged_houses_are_not_refetched(session):
    run(session, fake_api())
    session.commit()
    calls = []
    assert run(session, fake_api(calls=calls)) == []
    # Markets we hold a scan for send If-Modified-Since, so no commodity download.
    assert not [c for c in calls if c.url.path.endswith("/commodities")]


def test_item_name_lookup():
    client = blizzard.Client("us", "id", "secret", http=fake_api())
    assert client.item_name(2589) == "Linen Cloth"
    assert client.item_name(720) is None


def test_forever_addon_scans_join_their_megaserver(session):
    # A Forever client reports its shard; the shard's ruleset picks the market.
    from conftest import make_scan
    scan = make_scan(T0, [(2589, "Bob", 20, 100, 4)], faction="Alliance",
                     realm="CAMWOWEU4Realm6PvP", region="EU", interface=16001)
    scan["realm"]["connected"] = ["CAMWOWEU4Realm7PvP"]
    ingest_scan(session, scan)
    realms = list(session.scalars(select(DimRealm)))
    assert [(r.region, r.name, r.flavor) for r in realms] == [("EU", "Forever PvP", "forever")]
