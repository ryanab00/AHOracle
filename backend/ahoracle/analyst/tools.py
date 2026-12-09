"""Read-only market tools the analyst can call.

Every tool is a thin wrapper over the same analytics the website uses
(ahoracle.market, the crafting calculator), bound to one realm per
conversation. Tools return JSON text; prices are copper per unit with a
formatted copy ("12g 34s 56c") next to the important ones, so the model never
has to convert units itself.
"""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import dataclass, field

from anthropic import beta_tool
from anthropic.lib.tools import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import market
from ..baskets import INDICES
from ..models import FACTIONS, DimRealm, LiveAuctionBook, MarketDaily

DAY = 86400
MAX_ITEMS_PER_CALL = 25
MAX_HISTORY_DAYS = 120


def gold(copper) -> str | None:
    """12345 -> '1g 23s 45c'."""
    if copper is None:
        return None
    c = int(round(copper))
    g, s, cu = c // 10000, (c % 10000) // 100, c % 100
    if g:
        return f"{g}g {s}s {cu}c"
    return f"{s}s {cu}c" if s else f"{cu}c"


def date(ts) -> str | None:
    return time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else None


def _faction(faction: str) -> str:
    f = (faction or "").strip().capitalize()
    if f not in FACTIONS:
        raise ToolError(f"Unknown faction {faction!r}; use one of {', '.join(FACTIONS)}.")
    return f


def _ids(item_ids) -> list[int]:
    ids = [int(i) for i in item_ids or [] if int(i) > 0]
    if not ids:
        raise ToolError("Pass at least one item ID. Use search_items to find IDs by name.")
    if len(ids) > MAX_ITEMS_PER_CALL:
        raise ToolError(f"At most {MAX_ITEMS_PER_CALL} items per call.")
    return ids


@dataclass
class ToolContext:
    session: Session
    realm: DimRealm
    default_faction: str
    calls: list[dict] = field(default_factory=list)   # trace shown to the user


def build_tools(ctx: ToolContext) -> list:
    """The analyst's tool set, bound to one session and realm."""
    s, realm_id = ctx.session, ctx.realm.realm_id

    def traced(name: str, args: dict, fn):
        entry = {"name": name, "input": args, "ok": True}
        ctx.calls.append(entry)
        try:
            return json.dumps(fn(), default=str)
        except ToolError as e:
            entry["ok"] = False
            raise e
        except Exception as e:  # report, don't crash the conversation
            entry["ok"] = False
            raise ToolError(f"{name} failed: {e.__class__.__name__}: {e}") from e

    @beta_tool
    def search_items(query: str) -> str:
        """Find item IDs by name. Call this first whenever the user names an item,
        because every other tool takes item IDs. Returns up to 8 matches, best first.

        Args:
            query: Item name or part of it, e.g. "flask of the titans" or "dreamfoil".
        """
        return traced("search_items", {"query": query},
                      lambda: market.search_items(s, query, 8) or
                      {"matches": [], "note": "No item with that name has been seen on this realm."})

    @beta_tool
    def get_quotes(item_ids: list[int], faction: str = "") -> str:
        """Current price snapshot for items: ask (lowest unit buyout on the latest
        day with data), market value, supply, 1-day and 7-day change, and the
        30-day low/median/high, and risk flags (one seller controlling supply,
        a price spike or dip vs. the 14-day median, very few listings). Call
        this for "how much is X" and to compare items; mention any risk flags.

        Args:
            item_ids: Item IDs (from search_items), at most 25.
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
        """
        def run():
            f = _faction(faction or ctx.default_faction)
            out = []
            ids = _ids(item_ids)
            risk = market.risk_flags(s, realm_id, f, ids)
            for q in market.quotes(s, realm_id, f, ids):
                q["risk"] = [r["text"] for r in risk.get(q["item_id"], [])]
                spark = [p[1] for p in q.pop("spark", [])]
                q["range_30d"] = ({"low": gold(min(spark)), "median": gold(statistics.median(spark)),
                                   "high": gold(max(spark)), "days_with_data": len(spark)} if spark else None)
                q.update(ask_gold=gold(q["ask"]), market_gold=gold(q["market"]), as_of=date(q.pop("day")))
                out.append(q)
            return {"faction": f, "quotes": out}
        return traced("get_quotes", {"item_ids": item_ids, "faction": faction}, run)

    @beta_tool
    def get_price_history(item_id: int, faction: str = "", days: int = 30) -> str:
        """Daily price history for one item: ask, market value, supply, and units
        sold or gone (sold or expired) each day. Call this for trends, "is now a good time to
        buy/sell", or when the user asks how a price has moved.

        Args:
            item_id: Item ID (from search_items).
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
            days: How many days back from the newest data, 1-120.
        """
        def run():
            f = _faction(faction or ctx.default_faction)
            n = max(1, min(int(days), MAX_HISTORY_DAYS))
            newest = market.newest_day(s, realm_id, f)
            if newest is None:
                return {"faction": f, "points": [], "note": "No data for this faction."}
            rows = s.execute(
                select(MarketDaily).where(MarketDaily.realm_id == realm_id, MarketDaily.faction == f,
                                          MarketDaily.item_id == int(item_id),
                                          MarketDaily.day > newest - n * DAY)
                .order_by(MarketDaily.day)).scalars().all()
            return {"faction": f, "item": market.item_names(s, [item_id])[int(item_id)],
                    "points": [{"date": date(r.day), "ask": r.min_buyout, "market": r.market_value,
                                "supply": r.supply or None, "sold": r.sold_units or 0,
                                "gone": (r.sold_units or 0) + (r.unknown_units or 0),
                                "source": r.source or "scan"} for r in rows],
                    "note": "ask/market in copper per unit. sold = proven sales (needs scans a few "
                            "hours apart); gone = units that left the AH, sold or expired. With one "
                            "scan a day sold is usually 0, so judge demand by gone, not sold. Source "
                            "'scan' days have supply; other sources only record the lowest price seen."}
        return traced("get_price_history", {"item_id": item_id, "faction": faction, "days": days}, run)

    @beta_tool
    def get_buy_cost(item_id: int, quantity: int, faction: str = "") -> str:
        """Exact cost to buy `quantity` units right now by taking the cheapest
        listings in the latest full scan, plus how many units exist in total.
        Call this whenever the user wants to buy a specific amount; it is more
        accurate than ask x quantity because cheap stacks run out.

        Args:
            item_id: Item ID (from search_items).
            quantity: Units to buy, 1-100000.
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
        """
        def run():
            f = _faction(faction or ctx.default_faction)
            want = max(1, min(int(quantity), 100_000))
            rows = s.execute(
                select(LiveAuctionBook.unit_buyout_price, LiveAuctionBook.stack_size,
                       LiveAuctionBook.scan_timestamp)
                .where(LiveAuctionBook.realm_id == realm_id, LiveAuctionBook.faction == f,
                       LiveAuctionBook.item_id == int(item_id))
                .order_by(LiveAuctionBook.unit_buyout_price)).all()
            available = sum(r.stack_size for r in rows)
            taken = cost = listings = 0
            worst = None
            for price, stack, _ in rows:
                if taken >= want:
                    break
                # Classic AH stacks are bought whole.
                taken += stack
                cost += price * stack
                listings += 1
                worst = price
            return {
                "faction": f, "item": market.item_names(s, [item_id])[int(item_id)],
                "requested": want, "units_bought": taken, "fully_filled": taken >= want,
                "total_cost": cost, "total_cost_gold": gold(cost),
                "avg_unit": cost // taken if taken else None, "avg_unit_gold": gold(cost / taken) if taken else None,
                "most_expensive_unit_gold": gold(worst), "listings_used": listings,
                "units_available": available, "listings_available": len(rows),
                "scan_date": date(rows[0].scan_timestamp) if rows else None,
                "note": "Stacks are bought whole, so units_bought can exceed requested.",
            }
        return traced("get_buy_cost", {"item_id": item_id, "quantity": quantity, "faction": faction}, run)

    @beta_tool
    def compare_factions(item_ids: list[int]) -> str:
        """Ask price of items on the Alliance, Horde and Neutral AH side by side,
        with the cheapest side and the spread. Call this for cross-faction
        questions, arbitrage, or "which faction should I buy/sell on".

        Args:
            item_ids: Item IDs (from search_items), at most 25.
        """
        def run():
            ids = _ids(item_ids)
            per = {f: {q["item_id"]: q for q in market.quotes(s, realm_id, f, ids)} for f in FACTIONS}
            out = []
            for i in ids:
                asks = {f: per[f][i]["ask"] for f in FACTIONS if per[f][i]["ask"]}
                row = {"item_id": i, "item_name": per["Horde"][i]["item_name"],
                       "ask": {f: gold(a) for f, a in asks.items()},
                       "as_of": {f: date(per[f][i]["day"]) for f in asks}}
                if len(asks) >= 2:
                    lo, hi = min(asks, key=asks.get), max(asks, key=asks.get)
                    row.update(cheapest=lo, priciest=hi,
                               spread_gold=gold(asks[hi] - asks[lo]),
                               spread_pct=round((asks[hi] - asks[lo]) / asks[lo] * 100, 1))
                out.append(row)
            return {"items": out, "note": "Neutral AH (Gadgetzan/Booty Bay/Everlook) takes a 15% cut; "
                                          "faction AHs take 5%."}
        return traced("compare_factions", {"item_ids": item_ids}, run)

    @beta_tool
    def get_movers(faction: str = "", limit: int = 10) -> str:
        """Items whose latest ask moved most against their own 30-day median
        (liquid items only: 3+ competing listings). Call this for "what's
        moving", "what's hot", or market news.

        Args:
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
            limit: Gainers and losers to return, 1-20 each.
        """
        def run():
            f = _faction(faction or ctx.default_faction)
            m = market.movers(s, realm_id, f, limit=max(1, min(int(limit), 20)))
            for side in ("gainers", "losers"):
                for r in m[side]:
                    r.update(ask_gold=gold(r["ask"]), baseline_gold=gold(r["baseline"]))
            m["as_of"] = date(m["as_of"])
            return {"faction": f, **m}
        return traced("get_movers", {"faction": faction, "limit": limit}, run)

    @beta_tool
    def get_index(key: str, faction: str = "") -> str:
        """An economy index: a fixed basket of items priced daily and
        chain-linked from 100. Returns the level, 7/30-day change, today's
        basket cost and the cost of each basket item. Keys: raid (one raider's
        consumables for a night), herbs, metals, cloth, enchanting, dmf
        (Darkmoon Faire ticket turn-ins). Call this for the cost of raiding, or
        how a whole market segment is doing.

        Args:
            key: One of raid, herbs, metals, cloth, enchanting, dmf.
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
        """
        def run():
            if key not in INDICES:
                raise ToolError(f"Unknown index {key!r}; use one of {', '.join(INDICES)}.")
            f = _faction(faction or ctx.default_faction)
            idx = market.index_series(s, realm_id, f, key, days=60)
            pts = idx.pop("points")
            idx["recent_levels"] = [{"date": date(p["day"]), "level": p["level"]} for p in pts[-10:]]
            idx["cost_gold"] = gold(idx["cost"])
            for it in idx["items"]:
                it.update(ask_gold=gold(it["ask"]), cost_gold=gold(it["cost"]))
            return {"faction": f, **idx}
        return traced("get_index", {"key": key, "faction": faction}, run)

    @beta_tool
    def get_craft_cost(item_id: int, quantity: int = 1, faction: str = "") -> str:
        """Cheapest way to make `quantity` of a craftable item from current AH and
        vendor prices (recursively: buy, craft, or vendor each reagent), compared
        with buying the finished item. Call this for "should I craft or buy",
        crafting profit, or reagent shopping lists. Only items with known recipes
        (raid consumables and other priceable recipes) are supported.

        Args:
            item_id: Item ID of the crafted item (from search_items).
            quantity: How many to make, 1-1000.
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
        """
        def run():
            from .. import crafting
            f = _faction(faction or ctx.default_faction)
            n = max(1, min(int(quantity), 1000))
            cat = crafting.catalog(s, ctx.realm.flavor)
            recipe = cat.by_output.get(int(item_id))
            if recipe is None:
                raise ToolError("No recipe makes that item, so its craft cost can't be computed.")
            crafts = -(-n // recipe["output_qty"])
            [r] = crafting.price_recipes(s, realm_id, f, [recipe], crafts, cat)
            buy_cost = crafting.Book(s, realm_id, f, cat).buy(int(item_id), r["units"])
            craft_unit = r["unit_cost"]
            buy_unit = buy_cost / r["units"] if buy_cost is not None else None
            cheaper = None
            if craft_unit and buy_unit:
                cheaper = "craft" if craft_unit < buy_unit else "buy"
            return {
                "faction": f, "item": r["output_name"], "units": r["units"], "crafts": crafts,
                "recipe": r["name"], "profession": r["profession"], "required_skill": r["skill"],
                "craft_cost_gold": gold(r["craft_cost"]), "craft_per_unit_gold": gold(craft_unit),
                "reagents": [{"item": x["name"], "qty": x["qty"], "source": x["source"],
                              "cost_gold": gold(x["cost"]), "ah_supply": x["ah_supply"]} for x in r["reagents"]],
                "unpriced_reagents": r["missing"], "estimated_reagents": r["estimated"],
                "buy_cost_gold": gold(buy_cost), "buy_per_unit_gold": gold(buy_unit),
                "buy_units_available": r["output_supply"],
                "sell_price_gold": gold(r["sell_price"]),
                "profit_if_sold_gold": gold(r["profit"]), "cheaper_per_unit": cheaper,
                "note": "Reagents use their cheapest source (AH, Vendor, Craft). 'Estimate' means the AH "
                        "lacks enough supply and the recent price was used. Profit is after the AH cut.",
            }
        return traced("get_craft_cost", {"item_id": item_id, "quantity": quantity, "faction": faction}, run)

    @beta_tool
    def get_darkmoon_faire(faction: str = "", item_ids: list[int] | None = None) -> str:
        """Darkmoon Faire timing and its price effect on this realm. Returns
        whether the Faire is open or setting up now, where (Elwynn Forest or
        Mulgore) and when the next one opens, and per item: the typical ask in
        Faire weeks vs. the two weeks either side (median over past Faires),
        the premium %, the change in daily sales, and how many Faires that is
        based on. Call this for DMF timing, "buy before / sell during the
        Faire" questions, or turn-in item prices. Few cycles means weak evidence.

        Args:
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
            item_ids: Optional item IDs to check (max 25). Empty returns the
                ticket turn-ins plus the items with the biggest Faire premium.
        """
        def run():
            from .. import dmf
            f = _faction(faction or ctx.default_faction)
            ids = _ids(item_ids) if item_ids else None
            r = dmf.effect(s, realm_id, f, days=365, item_ids=ids, limit=10)
            st = r["status"]

            def week(w):
                return w and {"location": w["location"], "setup": date(w["setup"]),
                              "opens": date(w["opens"]), "closes": date(w["closes"] - DAY)}

            def row(x):
                return {"item_id": x["item_id"], "item": x["item_name"], "faires": x["cycles"],
                        "faire_ask_gold": gold(x["faire_ask"]), "normal_ask_gold": gold(x["base_ask"]),
                        "premium_pct": x["premium_pct"], "sales_change_pct": x["sales_change_pct"]}
            return {"faction": f, "now": st["phase"], "current": week(st["current"]), "next": week(st["next"]),
                    "faires_in_history": len(r["faires"]),
                    "items": [row(x) for x in (r["items"] if ids else r["turn_ins"] + [
                        x for x in r["items"] if not x["turn_in"]])],
                    "note": "Schedule: sets up the first Friday of the month, open the following Mon-Sun, "
                            "alternating Mulgore (even months) and Elwynn Forest (odd months)."}
        return traced("get_darkmoon_faire", {"faction": faction, "item_ids": item_ids}, run)

    @beta_tool
    def get_market_overview() -> str:
        """Size and freshness of each faction's AH on this realm: listings,
        units, distinct items, total buyout value, last full scan and newest
        data. Call this to check data freshness or for "how big/active is the AH".
        """
        def run():
            o = market.overview(s, realm_id)
            for f in o.values():
                f.update(market_cap_gold=gold(f["market_cap"]), last_scan=date(f["last_scan"]),
                         newest_day=date(f["newest_day"]))
            return {"realm": f"{ctx.realm.region}-{ctx.realm.name}", "factions": o}
        return traced("get_market_overview", {}, run)

    return [search_items, get_quotes, get_price_history, get_buy_cost, compare_factions,
            get_movers, get_index, get_craft_cost, get_darkmoon_faire, get_market_overview]
