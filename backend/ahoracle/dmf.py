"""Darkmoon Faire weeks and how prices behave around them (Classic Era).

The Faire comes once a month. Its schedule in Classic Era (since 2020):
it sets up on the first Friday of the month and is open the following
Monday through Sunday, alternating between Mulgore (even months) and Elwynn
Forest (odd months); the first Classic Faire was Mulgore, Feb 10-16 2020.
Days are UTC midnights, like market_daily, so a day is "faire" when the Faire
is open for most of it on US and EU servers.

What moves: turn-in materials and crafted turn-ins (tickets), plus raid
consumables, since guilds raid with the Sayge buff that week. `effect()`
measures it from history instead of assuming it: for each Faire week it
compares the item's average ask that week with the two weeks either side
(skipping the setup weekend), then takes the median across Faires so one odd
week can't dominate.
"""
from __future__ import annotations

import calendar
import statistics
import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from . import market
from .baskets import INDICES

DAY = 86400
MIN_FAIRE_DAYS = 2      # priced days needed inside a Faire week to use that cycle
MIN_BASE_DAYS = 3       # ... and in the weeks around it

# Ticket turn-ins (the "dmf" basket; IDs checked against names from real scans).
TURN_INS: dict[int, str] = {i: name for i, (name, _) in INDICES["dmf"]["items"].items()}


def _epoch(d: date) -> int:
    return calendar.timegm(d.timetuple())


def faire_open(year: int, month: int) -> date:
    """The Monday after the month's first Friday."""
    first = date(year, month, 1)
    first_friday = first + timedelta(days=(4 - first.weekday()) % 7)
    return first_friday + timedelta(days=3)


def location(month: int) -> str:
    return "Mulgore" if month % 2 == 0 else "Elwynn Forest"


def weeks(start: int, end: int) -> list[dict]:
    """Every Faire overlapping [start, end] (epochs), oldest first."""
    d = datetime.fromtimestamp(start, timezone.utc).date().replace(day=1) - timedelta(days=1)
    d = d.replace(day=1)
    out = []
    while _epoch(d) <= end:
        o = faire_open(d.year, d.month)
        opens = _epoch(o)
        if opens + 7 * DAY > start and opens - 3 * DAY <= end:
            out.append({"setup": opens - 3 * DAY, "opens": opens, "closes": opens + 7 * DAY,
                        "location": location(d.month)})
        d = (d + timedelta(days=32)).replace(day=1)
    return out


def phase(ts: int) -> str:
    """'faire', 'setup' (the Fri-Sun before) or 'off' for a moment in time."""
    for w in weeks(ts - 10 * DAY, ts + DAY):
        if w["opens"] <= ts < w["closes"]:
            return "faire"
        if w["setup"] <= ts < w["opens"]:
            return "setup"
    return "off"


def status(now: int | None = None) -> dict:
    """Where the Faire is now and when the next one opens."""
    now = int(now if now is not None else time.time())
    ws = weeks(now - 8 * DAY, now + 70 * DAY)
    current = next((w for w in ws if w["setup"] <= now < w["closes"]), None)
    upcoming = next(w for w in ws if w["opens"] > now)
    return {"phase": phase(now), "current": current, "next": upcoming,
            "days_until_next": round((upcoming["opens"] - now) / DAY, 1)}


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def effect(session: Session, realm_id: int, faction: str, days: int = 180,
           item_ids=None, limit: int = 25, min_cycles: int = 1, min_price: int = 100) -> dict:
    """How much each item's ask (and sales) rise in Faire weeks vs. the weeks around them.

    Per Faire: faire = the 7 open days; base = 14 days before the setup
    weekend + 14 days after it closes. premium = mean(faire ask) / mean(base
    ask) - 1. An item's figure is the median over the Faires it has data for.
    Sales are units gone per day (see _turnover_series), so one full scan a day is enough.
    """
    newest = market.newest_day(session, realm_id, faction)
    out = {"faction": faction, "as_of": newest, "status": status(), "faires": [],
           "turn_ins": [], "items": []}
    if newest is None:
        return out
    start = newest - days * DAY
    series = market._series(session, realm_id, faction, start - 17 * DAY, item_ids)
    sold = _turnover_series(session, realm_id, faction, start - 17 * DAY, item_ids)
    faires = [w for w in weeks(start, newest) if w["opens"] <= newest]
    out["faires"] = faires

    rows = []
    for item_id, pts in series.items():
        prices = {d: a for d, a, *_ in pts}
        cycles = []
        for w in faires:
            f = [p for d, p in prices.items() if w["opens"] <= d < w["closes"]]
            b = [p for d, p in prices.items()
                 if w["setup"] - 14 * DAY <= d < w["setup"] or w["closes"] <= d < w["closes"] + 14 * DAY]
            if len(f) >= MIN_FAIRE_DAYS and len(b) >= MIN_BASE_DAYS:
                fs = [n for d, n in sold.get(item_id, {}).items() if w["opens"] <= d < w["closes"]]
                bs = [n for d, n in sold.get(item_id, {}).items()
                      if w["setup"] - 14 * DAY <= d < w["setup"] or w["closes"] <= d < w["closes"] + 14 * DAY]
                cycles.append({"opens": w["opens"], "faire_ask": _mean(f), "base_ask": _mean(b),
                               "faire_sold": _mean(fs), "base_sold": _mean(bs)})
        if len(cycles) < min_cycles:
            continue
        base = statistics.median(c["base_ask"] for c in cycles)
        if base < min_price and item_id not in TURN_INS:
            continue
        prem = statistics.median(c["faire_ask"] / c["base_ask"] - 1 for c in cycles)
        vol = [c["faire_sold"] / c["base_sold"] - 1 for c in cycles
               if c["faire_sold"] is not None and c["base_sold"]]
        rows.append({"item_id": item_id, "cycles": len(cycles),
                     "faire_ask": int(statistics.median(c["faire_ask"] for c in cycles)),
                     "base_ask": int(base), "premium_pct": round(prem * 100, 1),
                     "sales_change_pct": round(statistics.median(vol) * 100, 1) if vol else None,
                     "turn_in": item_id in TURN_INS})
    names = market.item_names(session, [r["item_id"] for r in rows])
    for r in rows:
        r["item_name"] = TURN_INS.get(r["item_id"]) or names[r["item_id"]]
    out["turn_ins"] = sorted((r for r in rows if r["turn_in"]), key=lambda r: -r["premium_pct"])
    out["items"] = sorted(rows, key=lambda r: -r["premium_pct"])[:limit]
    out["laggards"] = sorted(rows, key=lambda r: r["premium_pct"])[:limit]
    return out


def _turnover_series(session, realm_id, faction, since, item_ids) -> dict[int, dict[int, float]]:
    """{item: {day: units gone per 24h}} from full scans.

    "Gone" is sold + vanished-unknown: with one scan a day nothing can be
    proven sold (any auction could have expired in 24h), but expiries are
    steady week to week, so a jump in units gone during the Faire is demand.
    Each day's count is divided by the hours its scans cover since the
    previous scan, so skipped days and extra scans don't skew the rate.
    """
    from sqlalchemy import select
    from .models import MarketDaily, ScanLog
    scans = sorted(session.scalars(
        select(ScanLog.scan_timestamp).where(ScanLog.realm_id == realm_id, ScanLog.faction == faction,
                                             ScanLog.scan_timestamp >= since - 30 * DAY)))
    covered: dict[int, int] = {}
    for prev, ts in zip(scans, scans[1:]):
        day = ts // DAY * DAY
        covered[day] = covered.get(day, 0) + (ts - prev)
    stmt = (select(MarketDaily.item_id, MarketDaily.day, MarketDaily.sold_units, MarketDaily.unknown_units)
            .where(MarketDaily.realm_id == realm_id, MarketDaily.faction == faction,
                   MarketDaily.day >= since, MarketDaily.source == "scan"))
    if item_ids is not None:
        stmt = stmt.where(MarketDaily.item_id.in_(list(item_ids)))
    out: dict[int, dict[int, float]] = {}
    for i, d, sold, unknown in session.execute(stmt):
        if covered.get(d):
            out.setdefault(i, {})[d] = ((sold or 0) + (unknown or 0)) * DAY / covered[d]
    return out
