import pytest
from sqlalchemy import select

from ahoracle import pipeline
from ahoracle.models import AuctionEventLog, DimRealm, LiveAuctionBook, MarketDaily
from ahoracle.realms import derive_flavor, slugify
from conftest import make_scan

DAY = 86400
T0 = 1_795_000_000 - (1_795_000_000 % DAY) + 3600  # 01:00 UTC on some day


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    """Pin "now" near T0: ingest prunes raw events older than 14 days, so with
    the real clock these tests broke once T0 aged past the retention window."""
    monkeypatch.setattr(pipeline.time, "time", lambda: T0 + 2 * 3600)


# ─── Pricing ─────────────────────────────────────────────────────────────

def test_market_value_ignores_overpriced_tail():
    rows = [(100, 20), (105, 20), (110, 20), (5000, 20), (9000, 20)]
    assert 100 <= pipeline.market_value(rows) <= 110


def test_market_value_single_listing():
    assert pipeline.market_value([(4200, 1)]) == 4200


def test_weighted_median():
    assert pipeline.weighted_median([(1, 1), (2, 1), (100, 10)]) == 100


# ─── Vanish classification ───────────────────────────────────────────────

def test_classify_sold_when_vanished_before_possible_expiry():
    # "Very long" (>12h left) gone after 1 hour: can't have expired.
    assert pipeline.classify_vanish(4, 3600) == "SOLD"


def test_classify_unknown_when_gap_too_long():
    assert pipeline.classify_vanish(4, 20 * 3600) == "UNKNOWN"
    assert pipeline.classify_vanish(0, 60) == "UNKNOWN"  # no time-left info


# ─── Realms ──────────────────────────────────────────────────────────────

def test_flavor_and_slug():
    assert slugify("Mirage Raceway") == "mirage-raceway"
    assert derive_flavor(11507, 0, False) == "era"
    assert derive_flavor(11507, 2, False) == "sod"
    assert derive_flavor(11507, 0, True) == "hardcore"
    assert derive_flavor(20505, 0, False) == "tbc"


# ─── End-to-end ingest ───────────────────────────────────────────────────

def test_first_scan_builds_book_and_daily_bar(session):
    r = pipeline.ingest_scan(session, make_scan(T0, [
        (13463, "A", 20, 100, 4), (13463, "B", 20, 120, 4), (2447, "C", 5, 50, 3),
    ]))
    session.commit()
    assert r["skipped"] is False and r["listings"] == 3 and r["vanished"] == 0

    realm = session.scalar(select(DimRealm))
    assert (realm.region, realm.slug, realm.flavor) == ("US", "doomhowl", "era")
    assert len(session.scalars(select(LiveAuctionBook)).all()) == 3

    bar = session.get(MarketDaily, ((T0 // DAY) * DAY, realm.realm_id, "Horde", 13463))
    assert bar.min_buyout == 100 and bar.supply == 40 and bar.scan_count == 1


def test_second_scan_detects_sold_relisted_and_duplicates(session):
    pipeline.ingest_scan(session, make_scan(T0, [
        (13463, "A", 20, 100, 4),
        (13463, "A", 20, 100, 4),   # identical duplicate stack
        (13463, "B", 20, 120, 4),   # B will undercut/repost
        (2447, "C", 5, 50, 4),      # this stack will vanish
    ]))
    r = pipeline.ingest_scan(session, make_scan(T0 + 3600, [
        (13463, "A", 20, 100, 4),   # one of the two A stacks remains
        (13463, "B", 20, 95, 4),    # B relisted cheaper
    ]))
    session.commit()

    kinds = sorted(e.disappearance_type for e in session.scalars(select(AuctionEventLog)))
    # The second A stack and the C stack sold (gone within 1h of ">12h left"); B relisted.
    assert kinds == ["RELISTED", "SOLD", "SOLD"]
    assert r["sold"] == 2 and r["relisted"] == 1

    realm_id = session.scalar(select(DimRealm.realm_id))
    day = (T0 // DAY) * DAY
    herb = session.get(MarketDaily, (day, realm_id, "Horde", 13463))
    assert herb.scan_count == 2 and herb.sold_units == 20 and herb.min_buyout == 95
    # Item 2447 sold out: bar keeps the earlier prices, records the sale, supply 0.
    gone = session.get(MarketDaily, (day, realm_id, "Horde", 2447))
    assert gone.sold_units == 5 and gone.supply == 0 and gone.min_buyout == 50


def test_unknown_seller_spellings_match_across_scans(session):
    pipeline.ingest_scan(session, make_scan(T0, [(1, "Unknown", 5, 10, 4)]))
    r = pipeline.ingest_scan(session, make_scan(T0 + 60, [(1, "", 5, 10, 4)]))
    assert r["vanished"] == 0
    assert session.scalar(select(LiveAuctionBook.seller)) is None


def test_no_relist_matching_without_seller_names(session):
    # Fast scans have no sellers: a new 20-stack at a new price is not
    # evidence that the old 20-stack was reposted.
    pipeline.ingest_scan(session, make_scan(T0, [(1, "", 20, 100, 4)]))
    r = pipeline.ingest_scan(session, make_scan(T0 + 60, [(1, "", 20, 90, 4)]))
    assert r["relisted"] == 0 and r["sold"] == 1


def test_duplicate_and_older_scans_are_skipped(session):
    pipeline.ingest_scan(session, make_scan(T0 + 100, [(1, "A", 1, 10, 4)]))
    assert pipeline.ingest_scan(session, make_scan(T0 + 100, [(1, "A", 1, 10, 4)]))["skipped"]
    assert "older" in pipeline.ingest_scan(session, make_scan(T0, [(1, "A", 1, 10, 4)]))["skipped"]


def test_realms_and_factions_are_isolated(session):
    pipeline.ingest_scan(session, make_scan(T0, [(1, "A", 1, 10, 4)], realm="Doomhowl"))
    r = pipeline.ingest_scan(session, make_scan(T0 + 60, [(1, "A", 1, 10, 4)], realm="Whitemane"))
    r2 = pipeline.ingest_scan(session, make_scan(T0 + 60, [(1, "A", 1, 10, 4)], faction="Alliance"))
    assert r["vanished"] == 0 and r2["vanished"] == 0
    # Two markets (Whitemane brings its connected realms along as members).
    assert len(session.scalars(select(DimRealm).where(DimRealm.market_realm_id.is_(None))).all()) == 2


def test_outliers_are_dropped_once_history_exists(session):
    pipeline.ingest_scan(session, make_scan(T0, [(1, "A", 10, 1000, 4)]))
    r = pipeline.ingest_scan(session, make_scan(T0 + 60, [
        (1, "A", 10, 1000, 4), (1, "X", 1, 1, 4), (1, "Y", 1, 10_000_000, 4),
    ]))
    assert r["dropped"] == 2 and r["listings"] == 1


def _prices(obs, source="aux", realm="Doomhowl", faction="Horde"):
    return {"kind": "prices", "source": source, "realm": {"region": "US", "name": realm},
            "faction": faction,
            "observations": [{"item_id": i, "day": d, "min_buyout": p, "quantity": q}
                             for (i, d, p, q) in obs]}


def test_price_points_fill_days_without_scans(session):
    day0 = (T0 // DAY) * DAY
    r = pipeline.ingest_prices(session, _prices([(13463, day0 - DAY, 1500, 40), (13463, day0 - 2 * DAY, 1600, None)]),
                               now=T0)
    assert r["written"] == 2
    realm_id = session.scalar(select(DimRealm.realm_id))
    bar = session.get(MarketDaily, (day0 - DAY, realm_id, "Horde", 13463))
    assert (bar.source, bar.min_buyout, bar.market_value, bar.supply) == ("aux", 1500, None, 40)

    # Re-importing is idempotent, and a cheaper observation from another addon wins.
    pipeline.ingest_prices(session, _prices([(13463, day0 - DAY, 1400, None)], source="auctionator"), now=T0)
    session.expire_all()
    assert session.get(MarketDaily, (day0 - DAY, realm_id, "Horde", 13463)).min_buyout == 1400


def test_price_points_never_override_scans(session):
    pipeline.ingest_scan(session, make_scan(T0, [(13463, "A", 20, 2000, 4)]), now=T0)
    day0 = (T0 // DAY) * DAY
    r = pipeline.ingest_prices(session, _prices([(13463, day0, 100, None)]), now=T0 + 60)
    assert r["written"] == 0 and r["kept_scan_days"] == 1
    session.expire_all()
    realm_id = session.scalar(select(DimRealm.realm_id))
    assert session.get(MarketDaily, (day0, realm_id, "Horde", 13463)).min_buyout == 2000


def test_scan_replaces_price_point_day(session):
    day0 = (T0 // DAY) * DAY
    pipeline.ingest_prices(session, _prices([(13463, day0, 1500, None)]), now=T0)
    pipeline.ingest_scan(session, make_scan(T0 + 60, [(13463, "A", 20, 2000, 4)]), now=T0 + 60)
    session.expire_all()
    realm_id = session.scalar(select(DimRealm.realm_id))
    bar = session.get(MarketDaily, (day0, realm_id, "Horde", 13463))
    # Becomes a scan bar; keeps the lower min buyout that was really observed earlier.
    assert (bar.source, bar.market_value, bar.min_buyout, bar.scan_count) == ("scan", 2000, 1500, 1)


def test_old_raw_events_are_pruned(session):
    pipeline.ingest_scan(session, make_scan(T0, [(1, "A", 1, 10, 4)]), now=T0)
    pipeline.ingest_scan(session, make_scan(T0 + 60, []), now=T0 + 60)
    assert len(session.scalars(select(AuctionEventLog)).all()) == 1
    later = T0 + (pipeline.RAW_EVENT_RETENTION_DAYS + 1) * DAY
    pipeline.ingest_scan(session, make_scan(later, [(2, "B", 1, 10, 4)]), now=later)
    assert session.scalars(select(AuctionEventLog)).all() == []


def test_whitemane_cluster_scans_file_under_whitemane(session):
    """Classic Era doesn't report connected realms, so the cluster map does."""
    scan = make_scan(T0, [(13463, "A", 20, 100, 4)], realm="Thunderfury", interface=11509)
    scan["realm"]["connected"] = ["Anathema", "ArcaniteReaper", "Whitemane"]   # as the client reports it
    r = pipeline.ingest_scan(session, scan)
    assert r["realm"] == "US-Whitemane Cluster"
    r2 = pipeline.ingest_scan(session, make_scan(T0 + 3600, [(2589, "B", 20, 50, 4)],
                                                 realm="Arcanite Reaper", interface=11509))
    assert r2["realm"] == "US-Whitemane Cluster" and r2["vanished"] == 1   # same AH as Thunderfury's scan
    from ahoracle.realms import cluster_names, find_realm
    market = find_realm(session, "US", "thunderfury")
    assert (market.name, market.slug) == ("Whitemane Cluster", "whitemane-cluster")
    assert find_realm(session, "US", "whitemane-cluster").realm_id == market.realm_id
    names = cluster_names(session, market)
    assert {"Thunderfury", "Arcanite Reaper", "Smolderweb"} <= set(names) and "ArcaniteReaper" not in names
    assert len(names) == 11   # the 10 realms + the cluster's own market row
    # Same name on another flavor (e.g. a Hardcore realm) isn't pulled in.
    r3 = pipeline.ingest_scan(session, make_scan(T0, [(13463, "A", 20, 100, 4)], realm="Doomhowl",
                                                 interface=11509, hardcore=True))
    assert r3["realm"] == "US-Doomhowl"
