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
        30-day low/median/high. Call this for "how much is X" and to compare items.

        Args:
            item_ids: Item IDs (from search_items), at most 25.
            faction: Alliance, Horde or Neutral AH. Empty means the user's faction.
        """
        def run():
            f = _faction(faction or ctx.default_faction)
            out = []
            for q in market.quotes(s, realm_id, f, _ids(item_ids)):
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
        sold or vanished each day. Call this for trends, "is now a good time to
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
                                "unknown_vanished": r.unknown_units or 0,
                                "source": r.source or "scan"} for r in rows],
                    "note": "ask/market in copper per unit. source 'scan' days have supply and "
                            "sales; other sources only record the lowest price seen."}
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
        consumables for a night), herbs, metals, cloth, enchanting. Call this for
        the cost of raiding, or how a whole market segment is doing.

        Args:
            key: One of raid, herbs, metals, cloth, enchanting.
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
            from ..api.routes import RECIPE_BY_OUTPUT, _item_listings_from_db, build_craft_cost
            f = _faction(faction or ctx.default_faction)
            n = max(1, min(int(quantity), 1000))
            if int(item_id) not in RECIPE_BY_OUTPUT:
                raise ToolError("No recipe on file for that item, so its craft cost can't be computed.")
            book = _item_listings_from_db(s, realm_id, f)
            recipe = RECIPE_BY_OUTPUT[int(item_id)]
            per_output = max(1, int(recipe.get("output_quantity", 1)))
            crafts = -(-n // per_output)
            # Price the craft route explicitly (each reagent at its own cheapest
            # source), so it can be compared with buying the finished item.
            reagents, craft_total, craft_ok = [], 0, True
            names = market.item_names(s, [int(k) for k in recipe["reagents"]])
            for rid, per in recipe["reagents"].items():
                need = int(per) * crafts
                sub = build_craft_cost(int(rid), need, book, RECIPE_BY_OUTPUT)
                craft_ok &= sub["complete"]
                craft_total += sub["cost"] if sub["complete"] else 0
                reagents.append({"item": names[int(rid)], "qty": need, "source": sub["source"],
                                 "cost_gold": gold(sub["cost"]) if sub["complete"] else None,
                                 "available": sub["complete"]})
            craft = {"cost": craft_total, "complete": craft_ok}
            buy = get_buy_cost.call({"item_id": int(item_id), "quantity": n, "faction": f})
            ctx.calls.pop()  # internal call; keep the user-facing trace to what the model asked for
            buy = json.loads(buy)
            buy_cost = buy["total_cost"] if buy["fully_filled"] else None
            craft_cost = craft["cost"] if craft["complete"] else None
            # Compare per unit: stacks are bought whole, so the buy side may overshoot n.
            buy_unit = buy_cost / buy["units_bought"] if buy_cost else None
            craft_unit = craft_cost / (crafts * per_output) if craft_cost else None
            cheaper = None
            if buy_unit and craft_unit:
                cheaper = "craft" if craft_unit < buy_unit else "buy"
            return {
                "faction": f, "item": market.item_names(s, [item_id])[int(item_id)], "quantity": n,
                "recipe": recipe.get("name"), "profession": recipe.get("profession"),
                "crafts": crafts, "outputs_per_craft": per_output,
                "craft_cost_gold": gold(craft_cost), "craft_per_unit_gold": gold(craft_unit),
                "all_reagents_available": craft["complete"], "reagents": reagents,
                "priced_reagents_subtotal_gold": gold(craft_total) if not craft["complete"] else None,
                "buy_cost_gold": gold(buy_cost), "buy_per_unit_gold": gold(buy_unit),
                "buy_units_available": buy["units_available"],
                "cheaper_per_unit": cheaper,
                "note": "Each reagent is priced at its cheapest source (AH, vendor or crafting it). "
                        "A null cost means not enough supply on the AH to price it.",
            }
        return traced("get_craft_cost", {"item_id": item_id, "quantity": quantity, "faction": faction}, run)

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
            get_movers, get_index, get_craft_cost, get_market_overview]
