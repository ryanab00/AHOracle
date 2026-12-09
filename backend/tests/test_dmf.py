"""Darkmoon Faire calendar and the Faire-week price effect."""
import calendar
from datetime import date

from ahoracle import dmf, pipeline
from ahoracle.models import MarketDaily, ScanLog
from ahoracle.realms import get_or_create_realm

DAY = 86400


def ts(y, m, d):
    return calendar.timegm(date(y, m, d).timetuple())


def test_schedule_matches_known_faires():
    # Classic's first Faires: Mulgore Feb 10-16 2020, Elwynn Mar 9-15 2020.
    assert (dmf.faire_open(2020, 2), dmf.location(2)) == (date(2020, 2, 10), "Mulgore")
    assert (dmf.faire_open(2020, 3), dmf.location(3)) == (date(2020, 3, 9), "Elwynn Forest")
    # A month starting on Friday: setup that day, open Monday the 4th.
    assert dmf.faire_open(2027, 1) == date(2027, 1, 4)


def test_phase_and_status():
    assert dmf.phase(ts(2026, 12, 4)) == "setup"        # first Friday
    assert dmf.phase(ts(2026, 12, 7)) == "faire"
    assert dmf.phase(ts(2026, 12, 13) + 3600) == "faire"
    assert dmf.phase(ts(2026, 12, 14)) == "off"
    st = dmf.status(ts(2026, 12, 20))
    assert st["phase"] == "off" and st["current"] is None
    assert st["next"]["opens"] == ts(2027, 1, 4) and st["next"]["location"] == "Elwynn Forest"


def _bar(session, realm, item, day, ask, gone=0):
    pipeline.bulk_upsert(session, MarketDaily, [{
        "day": day, "realm_id": realm.realm_id, "faction": "Horde", "item_id": item, "source": "scan",
        "open_price": ask, "high_price": ask, "low_price": ask, "close_price": ask, "market_value": ask,
        "min_buyout": ask, "median_price": ask, "supply": 20, "listings": 5, "scan_count": 1,
        "sold_units": 0, "sold_value": 0, "unknown_units": gone,   # daily scans: nothing provably sold
    }], ["day", "realm_id", "faction", "item_id"])


def test_effect_measures_faire_premium_per_cycle(session):
    realm = get_or_create_realm(session, "US", "Whitemane", "era")
    session.flush()
    start, end = ts(2026, 9, 1), ts(2026, 11, 30)
    faire_days = {d for w in dmf.weeks(start, end) for d in range(w["opens"], w["closes"], DAY)}
    for day in range(start, end + DAY, DAY):
        if day == start + 20 * DAY:      # a skipped day: the next scan covers 48h
            continue
        on = day in faire_days
        skipped = day == start + 21 * DAY
        session.add(ScanLog(realm_id=realm.realm_id, faction="Horde", scan_timestamp=day + 20 * 3600,
                            listing_count=1, ingested_at=day))
        _bar(session, realm, 5134, day, 150 if on else 100, gone=(60 if skipped else 30) if on else (20 if skipped else 10))
        _bar(session, realm, 2589, day, 400)                                         # Linen: flat
    r = dmf.effect(session, realm.realm_id, "Horde", days=120)
    paw = next(x for x in r["turn_ins"] if x["item_id"] == 5134)
    assert paw["premium_pct"] == 50.0 and paw["sales_change_pct"] == 200.0 and paw["cycles"] >= 3
    assert paw["item_name"] == "Small Furry Paw"
    linen = next(x for x in r["items"] if x["item_id"] == 2589)
    assert linen["premium_pct"] == 0.0 and not linen["turn_in"]
    assert r["items"][0]["item_id"] == 5134


def test_api_and_analyst_tool(session):
    from ahoracle.analyst.tools import ToolContext, build_tools
    realm = get_or_create_realm(session, "US", "Whitemane", "era")
    session.flush()
    tools = {t.name: t for t in build_tools(ToolContext(session=session, realm=realm, default_faction="Horde"))}
    import json
    out = json.loads(tools["get_darkmoon_faire"].call({}))
    assert out["now"] in ("faire", "setup", "off") and out["next"]["location"] in ("Mulgore", "Elwynn Forest")
