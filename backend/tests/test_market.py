from sqlalchemy import select

from ahoracle import market, pipeline
from ahoracle.baskets import INDICES
from ahoracle.models import DimItem, DimRealm, MarketDaily

DAY = 86400
D0 = 1_790_000_000 // DAY * DAY


def _realm(session):
    from ahoracle.realms import get_or_create_realm
    r = get_or_create_realm(session, "US", "Testrealm", "era")
    session.flush()
    return r


def _bar(session, realm, item, day, ask, listings=5, supply=20, faction="Horde"):
    pipeline.bulk_upsert(session, MarketDaily, [{
        "day": D0 + day * DAY, "realm_id": realm.realm_id, "faction": faction, "item_id": item,
        "source": "scan", "open_price": ask, "high_price": ask, "low_price": ask, "close_price": ask,
        "market_value": ask, "min_buyout": ask, "median_price": ask, "supply": supply,
        "listings": listings, "scan_count": 1, "sold_units": 0, "sold_value": 0, "unknown_units": 0,
    }], ["day", "realm_id", "faction", "item_id"])


def test_chain_linked_index_ignores_coverage_changes(session, monkeypatch):
    realm = _realm(session)
    monkeypatch.setitem(INDICES, "test", {"label": "T", "description": "",
                                          "items": {1: ("A", 1), 2: ("B", 1), 3: ("C", 1), 4: ("D", 1)}})
    # Days 0-1: four items, flat prices. Day 2+: expensive item 4 disappears for
    # longer than the fill window. A naive basket sum would crash; prices didn't.
    for d in range(0, 12):
        for item, price in ((1, 100), (2, 100), (3, 100)):
            _bar(session, realm, item, d, price)
    _bar(session, realm, 4, 0, 10_000)
    _bar(session, realm, 4, 1, 10_000)
    _bar(session, realm, 1, 12, 200)  # a real move: item 1 doubles
    _bar(session, realm, 2, 12, 100)
    _bar(session, realm, 3, 12, 100)

    idx = market.index_series(session, realm.realm_id, "Horde", "test", days=30)
    levels = [p["level"] for p in idx["points"]]
    assert levels[0] == 100.0 and set(levels[:-1]) == {100.0}
    assert idx["latest"] == round(100 * 400 / 300, 2)       # only item 1's doubling counts
    assert idx["points"][-1]["coverage"] == 0.75 and idx["cost"] == 400


def test_movers_filters_thin_markets_and_uses_robust_baseline(session):
    realm = _realm(session)
    for d in range(10):
        _bar(session, realm, 10, d, 1000 + (5000 if d == 3 else 0))   # one odd day
        _bar(session, realm, 11, d, 1000, listings=1)                  # one lone stack
        _bar(session, realm, 12, d, 1000)
    _bar(session, realm, 10, 10, 2000)          # liquid item doubles
    _bar(session, realm, 11, 10, 50_000, listings=1)
    _bar(session, realm, 12, 10, 1000)          # unchanged
    session.add(DimItem(item_id=10, item_name="Liquid Herb"))
    session.flush()

    m = market.movers(session, realm.realm_id, "Horde")
    assert [g["item_id"] for g in m["gainers"]] == [10]      # lone stack excluded, flat item excluded
    g = m["gainers"][0]
    assert g["baseline"] == 1000 and g["change_pct"] == 100.0 and g["item_name"] == "Liquid Herb"


def test_quotes_changes_and_spark(session):
    realm = _realm(session)
    for d, p in ((0, 100), (6, 150), (7, 200)):
        _bar(session, realm, 20, d, p)
    [q] = market.quotes(session, realm.realm_id, "Horde", [20])
    assert q["ask"] == 200 and q["change_1d"] == round((200 - 150) / 150 * 100, 2)
    assert q["change_7d"] == 100.0 and len(q["spark"]) == 3
    [missing] = market.quotes(session, realm.realm_id, "Horde", [99])
    assert missing["ask"] is None and missing["item_name"] == "Item #99"


def test_search_ranks_exact_then_prefix(session):
    session.add_all([DimItem(item_id=1, item_name="Dream Dust"), DimItem(item_id=2, item_name="Dreamfoil"),
                     DimItem(item_id=3, item_name="Greater Dreamfoil Pouch"), DimItem(item_id=4, item_name="Dreamfoil Seed")])
    session.flush()
    assert [r["item_id"] for r in market.search_items(session, "dreamfoil")] == [2, 4, 3]
    assert market.search_items(session, "13463")[0]["item_id"] == 13463
    assert market.search_items(session, "  ") == []


def test_overview_counts_live_book(session):
    from conftest import make_scan
    pipeline.ingest_scan(session, make_scan(1_795_000_000, [(1, "A", 10, 100, 4), (1, "B", 5, 200, 4)]))
    realm_id = session.scalar(select(DimRealm.realm_id))
    h = market.overview(session, realm_id)["Horde"]
    assert (h["listings"], h["units"], h["market_cap"], h["sellers"]) == (2, 15, 2000, 2)


def test_health_reports_freshness_and_suggestions(session):
    from conftest import make_scan
    realm = _realm(session)
    now = D0 + 40 * DAY
    for d in (30, 35, 39):
        pipeline.ingest_scan(session, make_scan(D0 + d * DAY + 3600, [(2589, "A", 20, 50, 4)],
                                                realm="Testrealm"), now=now)
    pipeline.ingest_scan(session, make_scan(D0 + 20 * DAY, [(2589, "A", 20, 50, 4)], realm="Testrealm",
                                            faction="Alliance"), now=now)
    session.commit()
    h = market.health(session, realm.realm_id, now=now)
    by = {f["faction"]: f for f in h["factions"]}
    assert by["Horde"]["status"] == "fresh" and by["Horde"]["scans"] == 3 and len(by["Horde"]["scan_days"]) == 3
    assert by["Alliance"]["status"] == "old" and by["Neutral"]["status"] == "none"
    texts = " ".join(s["text"] for s in h["suggestions"])
    assert "Alliance AH was last scanned 20.0 days ago" in texts
    assert all(s["faction"] != "Neutral" for s in h["suggestions"])   # never scanned: optional
    assert h["suggestions"][0]["faction"] == "Alliance"


def test_risk_flags(session):
    from ahoracle.models import LiveAuctionBook
    realm = _realm(session)
    for d in range(10):
        _bar(session, realm, 1, d, 100)
        _bar(session, realm, 2, d, 100)
    _bar(session, realm, 1, 10, 200)     # spiked
    _bar(session, realm, 2, 10, 100)
    rows = [(1, "Bob", 20), (1, "Bob", 20), (1, "Amy", 5),       # Bob holds 40/45
            (2, "A", 5), (2, "B", 5), (2, "C", 5)]
    session.add_all([LiveAuctionBook(realm_id=realm.realm_id, faction="Horde", scan_timestamp=1, item_id=i,
                                     seller=s, stack_size=n, unit_buyout_price=100, time_left=4) for i, s, n in rows])
    session.add(LiveAuctionBook(realm_id=realm.realm_id, faction="Horde", scan_timestamp=1, item_id=3,
                                seller="Solo", stack_size=1, unit_buyout_price=5, time_left=4))
    session.flush()
    flags = market.risk_flags(session, realm.realm_id, "Horde", [1, 2, 3])
    assert {f["code"] for f in flags[1]} == {"control", "spike"}
    assert "89%" in flags[1][0]["text"] and "100% above" in flags[1][1]["text"]
    assert 2 not in flags                                   # three sellers, steady price
    assert [f["code"] for f in flags[3]] == ["thin"]        # one stack of one unit: thin, not "control"
