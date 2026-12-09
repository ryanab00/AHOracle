"""Recipes and craft-vs-buy pricing.

Recipes come from the bundled LibProfessionDB data (backend/data/professions/:
every Classic profession, ~1,400 recipes that produce an item). Each reagent is
priced at its cheapest source:

  AH      walk the cheapest listings of the latest full scan (stacks bought whole)
  Vendor  approximate vendor price (data/vendor_prices.json)
  Craft   recursively, when the reagent is itself craftable (e.g. Stonescale Oil)

Recipes players record in game (the addon reads profession windows; see
CapturedRecipe) are merged in per game flavor and win over the bundled data,
which is how new game versions like WoW Forever get their recipes.

A recipe is always priced as far as the data allows: reagents that can't be
priced are listed in `missing` instead of zeroing the whole recipe.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import market
from .models import CapturedRecipe, DimItem, LiveAuctionBook, MarketDaily
from .sources.luasv import _Parser

DATA = Path(__file__).resolve().parent.parent / "data" / "professions"
VENDOR_FILE = Path(__file__).resolve().parent / "data" / "vendor_prices.json"
LEGACY_RECIPES = Path(__file__).resolve().parent / "api" / "recipes.json"

AH_CUT = {"Alliance": 0.05, "Horde": 0.05, "Neutral": 0.15}
MAX_DEPTH = 6

# Raid consumables: item -> (type, roles that use it). "all" = everyone.
TANK, MELEE, CASTER, HEALER = "tank", "melee", "caster", "healer"
RAID_CONSUMABLES: dict[int, tuple[str, tuple[str, ...]]] = {
    13510: ("flask", (TANK, "all")), 13511: ("flask", (CASTER, HEALER)), 13512: ("flask", (CASTER,)),
    13513: ("flask", ("all",)), 13506: ("flask", ("all",)),
    13446: ("potion", ("all",)), 13444: ("potion", (CASTER, HEALER)), 3387: ("potion", ("all",)),
    5634: ("potion", ("all",)), 13442: ("potion", (MELEE,)), 20007: ("potion", (CASTER, HEALER)),
    20004: ("potion", (TANK, MELEE)), 9030: ("potion", ("all",)),
    13457: ("protection", ("all",)), 13456: ("protection", ("all",)), 13458: ("protection", ("all",)),
    13459: ("protection", ("all",)), 13461: ("protection", ("all",)), 13455: ("protection", (TANK,)),
    13452: ("elixir", (MELEE,)), 13454: ("elixir", (CASTER,)), 9206: ("elixir", (MELEE,)),
    13445: ("elixir", (TANK,)), 3825: ("elixir", (TANK,)), 9187: ("elixir", (MELEE,)),
    9155: ("elixir", (CASTER,)), 21546: ("elixir", (CASTER,)),
    20452: ("food", (MELEE,)), 13928: ("food", (MELEE,)), 13931: ("food", (CASTER, HEALER)),
    18254: ("food", (CASTER,)), 21023: ("food", (TANK, "all")), 13935: ("food", (TANK,)),
    18262: ("weapon", (MELEE, TANK)), 12404: ("weapon", (MELEE, TANK)), 20749: ("weapon", (CASTER,)),
    20748: ("weapon", (HEALER,)), 18641: ("explosive", ("all",)), 10646: ("explosive", ("all",)),
    8956: ("explosive", ("all",)),
}
CONSUMABLE_IDS = list(RAID_CONSUMABLES)
LEVELING_PROFESSIONS = ("Alchemy", "Cooking", "First Aid")
CONSUMABLE_TYPES = ("flask", "potion", "protection", "elixir", "food", "bandage", "weapon", "explosive", "other")


def consumable_type(recipe: dict) -> str | None:
    """Type of a leveling consumable from its recipe, or None if it isn't one."""
    name, prof = recipe["name"], recipe["profession"]
    if prof == "Cooking":
        return "food"
    if prof == "First Aid":
        return "bandage" if "Bandage" in name else "other"
    if prof != "Alchemy" or name.startswith("Transmute") or "Stone" in name:
        return None
    for word, kind in (("Flask", "flask"), ("Protection", "protection"), ("Potion", "potion"),
                       ("Elixir", "elixir"), ("Oil", "weapon")):
        if word in name:
            return kind
    return "other"


def estimated_level(skill: int) -> int:
    """Rough required level from recipe skill (skill 300 ~ level 55-60), for
    items no scan has reported a level for yet."""
    return max(1, min(60, round((skill - 25) / 5)))


def consumables(session: Session, realm_id: int, faction: str, flavor: str, crafts: int = 1,
                scope: str = "raid", role: str = "", kind: str = "", max_level: int | None = None) -> list[dict]:
    """Consumables priced craft vs. buy, tagged with type/roles/level and filtered.

    scope: raid (endgame raid consumes), leveling (every potion, elixir, food and
    bandage), or all."""
    cat = catalog(session, flavor)
    picked = []
    for item_id, r in cat.by_output.items():
        if item_id in RAID_CONSUMABLES:
            t, roles = RAID_CONSUMABLES[item_id]
            if scope not in ("raid", "all"):
                continue
            picked.append((r, t, roles, True))
        elif scope in ("leveling", "all") and r["profession"] in LEVELING_PROFESSIONS:
            t = consumable_type(r)
            if t:
                picked.append((r, t, ("all",), False))
    levels = dict(session.execute(select(DimItem.item_id, DimItem.required_level).where(
        DimItem.item_id.in_([r["output_item_id"] for r, *_ in picked]),
        DimItem.required_level.is_not(None))).all()) if picked else {}
    keep = []
    for r, t, roles, raid in picked:
        lvl = levels.get(r["output_item_id"])
        est = lvl is None
        lvl = estimated_level(r["skill"]) if est else lvl
        if role and role not in roles and "all" not in roles:
            continue
        if kind and t != kind:
            continue
        if max_level is not None and lvl > max_level:
            continue
        keep.append((r, {"type": t, "roles": list(roles), "raid": raid,
                         "required_level": lvl, "level_estimated": est}))
    priced = price_recipes(session, realm_id, faction, [r for r, _ in keep], crafts, cat)
    out = [{**p, **tags} for p, (_, tags) in zip(priced, keep)]
    order = {t: i for i, t in enumerate(CONSUMABLE_TYPES)}
    return sorted(out, key=lambda x: (not x["raid"], order.get(x["type"], 99), -x["required_level"]))


def _load_table(path: Path, loader: str) -> tuple[int, dict]:
    data = path.read_bytes()
    m = re.search(rb"lib:" + loader.encode() + rb"\(\s*(\d+)\s*,\s*", data)
    if not m:
        return 0, {}
    return int(m.group(1)), _Parser(data, m.end()).value()


@lru_cache(maxsize=1)
def recipes() -> dict[int, dict]:
    """spell_id -> {spell_id, name, profession, output_item_id, output_qty, reagents, skill}"""
    legacy = {}
    if LEGACY_RECIPES.exists():
        for r in json.loads(LEGACY_RECIPES.read_text(encoding="utf-8")):
            legacy[int(r["output_item_id"])] = int(r.get("output_quantity") or 1)
    out = {}
    for core in sorted((DATA / "core").glob("*.lua")):
        skill_line, table = _load_table(core, "LoadCore")
        if not table:
            continue
        names_path = DATA / "names" / core.name
        _, names = _load_table(names_path, "LoadNames") if names_path.exists() else (0, {})
        for spell_id, r in table.items():
            item = r.get("craftedItemId")
            reagents = r.get("reagents") or {}
            if not item or not reagents:
                continue  # enchants on gear etc. produce no tradeable item
            out[int(spell_id)] = {
                "spell_id": int(spell_id),
                "name": (names.get(spell_id) or {}).get("name") or f"Recipe {spell_id}",
                "profession": core.stem.replace("Firstaid", "First Aid"),
                "output_item_id": int(item),
                "output_qty": legacy.get(int(item), 1),
                "reagents": {int(k): int(v) for k, v in reagents.items()},
                "skill": int(r.get("requiredSkill") or 0),
                # Skill-up colors: orange (always) from [0], yellow [1], green [2], grey [3].
                "difficulty": [int(x) for x in (r.get("difficulty") or [])][:4] or None,
                # Learned from a recipe item (vendor or drop) rather than a trainer.
                "recipe_item_id": int(r["itemId"]) if r.get("itemId") else None,
            }
    return out


@lru_cache(maxsize=1)
def recipes_by_output() -> dict[int, dict]:
    return Catalog(recipes()).by_output


# Flavors the bundled (original Classic) recipe data applies to.
BUNDLED_FLAVORS = {"era", "hardcore", "sod", "anniversary", "forever", "unknown"}


class Catalog:
    """The recipes known for one game flavor."""

    def __init__(self, recipes: dict[int, dict]):
        self.recipes = recipes
        self.by_output: dict[int, dict] = {}
        # Prefer recorded recipes, then the lowest-skill recipe for an item.
        for r in sorted(recipes.values(), key=lambda r: (not r.get("captured"), r["skill"])):
            self.by_output.setdefault(r["output_item_id"], r)

    def professions(self) -> list[str]:
        return sorted({r["profession"] for r in self.recipes.values()})


def _synthetic_id(key: str) -> int:
    import zlib
    return -(zlib.crc32(key.encode("utf-8")) & 0x7FFFFFFF)  # negative: no real spell id


def catalog(session: Session, flavor: str | None) -> Catalog:
    """Bundled recipes (where they apply) merged with recipes recorded for `flavor`.

    A recorded recipe replaces the bundled one with the same profession and
    name, or the same profession and output item (recipes change between
    game versions). Recorded recipes that make no item (enchants) are skipped.
    """
    base = recipes() if (flavor or "unknown") in BUNDLED_FLAVORS else {}
    merged = dict(base)
    by_key = {(r["profession"], r["name"]): sid for sid, r in base.items()}
    by_out = {(r["profession"], r["output_item_id"]): sid for sid, r in base.items()}
    for row in session.scalars(select(CapturedRecipe).where(CapturedRecipe.flavor == (flavor or "unknown"))):
        if not row.output_item_id:
            continue
        old = by_key.get((row.profession, row.name)) or by_out.get((row.profession, row.output_item_id))
        bundled = merged.pop(old, None) if old is not None else None
        sid = row.spell_id or (bundled or {}).get("spell_id") or _synthetic_id(row.recipe_key)
        merged[sid] = {
            "spell_id": sid, "name": row.name, "profession": row.profession,
            "output_item_id": int(row.output_item_id), "output_qty": max(1, row.made_min),
            "reagents": {int(k): int(v) for k, v in json.loads(row.reagents).items()},
            "skill": (bundled or {}).get("skill", 0), "captured": True,
            "last_seen": row.last_seen,
        }
    return Catalog(merged)


@lru_cache(maxsize=1)
def vendor_prices() -> dict[int, int]:
    if not VENDOR_FILE.exists():
        return {}
    return {int(k): int(v["buy"]) for k, v in json.loads(VENDOR_FILE.read_text(encoding="utf-8")).items()}


def professions() -> list[str]:
    return sorted({r["profession"] for r in recipes().values()})


class Book:
    """One faction's latest order book, plus each item's recent market price."""

    def __init__(self, session: Session, realm_id: int, faction: str, catalog: Catalog | None = None):
        self.faction = faction
        self.catalog = catalog or Catalog(recipes())
        self.listings: dict[int, list[tuple[int, int]]] = {}
        for item_id, price, stack in session.execute(
            select(LiveAuctionBook.item_id, LiveAuctionBook.unit_buyout_price, LiveAuctionBook.stack_size)
            .where(LiveAuctionBook.realm_id == realm_id, LiveAuctionBook.faction == faction)
            .order_by(LiveAuctionBook.item_id, LiveAuctionBook.unit_buyout_price)
        ):
            self.listings.setdefault(item_id, []).append((int(price), int(stack)))
        # Latest known market value per item (used when an output isn't listed right now).
        newest = market.newest_day(session, realm_id, faction) or 0
        sub = (select(MarketDaily.item_id, func.max(MarketDaily.day).label("d"))
               .where(MarketDaily.realm_id == realm_id, MarketDaily.faction == faction,
                      MarketDaily.day >= newest - 14 * 86400)
               .group_by(MarketDaily.item_id).subquery())
        self.recent: dict[int, int] = {}
        for item_id, mv, mb in session.execute(
            select(MarketDaily.item_id, MarketDaily.market_value, MarketDaily.min_buyout)
            .join(sub, (MarketDaily.item_id == sub.c.item_id) & (MarketDaily.day == sub.c.d))
            .where(MarketDaily.realm_id == realm_id, MarketDaily.faction == faction)
        ):
            if mv or mb:
                self.recent[item_id] = int(mv or mb)

    def supply(self, item_id: int) -> int:
        return sum(s for _, s in self.listings.get(item_id, []))

    def buy(self, item_id: int, qty: int) -> int | None:
        """Cost of the cheapest `qty` units, or None if the AH doesn't have that many.

        Counts only the units needed (leftovers from a whole stack keep their value).
        """
        total = taken = 0
        for price, stack in self.listings.get(item_id, []):
            take = min(stack, qty - taken)
            total += price * take
            taken += take
            if taken >= qty:
                return total
        return None

    def ask(self, item_id: int) -> int | None:
        rows = self.listings.get(item_id)
        return rows[0][0] if rows else None


def cheapest(item_id: int, qty: int, book: Book, depth: int = 0, path: frozenset = frozenset()) -> dict:
    """Cheapest source for `qty` of an item: {source, cost, unit} or source None."""
    options = []
    vendor = vendor_prices().get(item_id)
    if vendor is not None:
        options.append({"source": "Vendor", "cost": vendor * qty})
    ah = book.buy(item_id, qty)
    if ah is not None:
        options.append({"source": "AH", "cost": ah})
    recipe = book.catalog.by_output.get(item_id)
    if recipe and depth < MAX_DEPTH and item_id not in path:
        crafts = -(-qty // recipe["output_qty"])
        total, ok = 0, True
        for rid, per in recipe["reagents"].items():
            sub = cheapest(rid, per * crafts, book, depth + 1, path | {item_id})
            if sub["source"] is None:
                ok = False
                break
            total += sub["cost"]
        if ok:
            options.append({"source": "Craft", "cost": total})
    if not options:
        # Not enough on the AH right now: estimate from the current/recent price, flagged.
        unit = book.ask(item_id) or book.recent.get(item_id)
        if unit:
            return {"source": "Estimate", "cost": unit * qty, "unit": unit}
        return {"source": None, "cost": None, "unit": None}
    best = min(options, key=lambda o: o["cost"])
    return {**best, "unit": best["cost"] / qty}


def price_recipe(recipe: dict, crafts: int, book: Book, names: dict[int, str]) -> dict:
    """Craft cost (from each reagent's cheapest source) vs. selling or buying the output."""
    reagents, cost, missing, estimated = [], 0, [], []
    max_crafts = None
    for rid, per in recipe["reagents"].items():
        need = per * crafts
        src = cheapest(rid, need, book)
        if src["source"] is None:
            missing.append(names.get(rid, f"Item #{rid}"))
        else:
            cost += src["cost"]
            if src["source"] == "Estimate":
                estimated.append(names.get(rid, f"Item #{rid}"))
        # How many crafts the AH supply of this reagent allows (vendor/craftable: unlimited).
        if src["source"] in ("AH", "Estimate"):
            possible = book.supply(rid) // per
            max_crafts = possible if max_crafts is None else min(max_crafts, possible)
        reagents.append({"item_id": rid, "name": names.get(rid, f"Item #{rid}"), "qty": need,
                         "source": src["source"], "cost": src["cost"],
                         "unit": round(src["unit"]) if src["unit"] is not None else None,
                         "ah_supply": book.supply(rid)})
    units = crafts * recipe["output_qty"]
    out_id = recipe["output_item_id"]
    sell = book.ask(out_id) or book.recent.get(out_id)
    cut = AH_CUT.get(book.faction, 0.05)
    complete = not missing
    revenue = int(sell * units * (1 - cut)) if sell else None
    profit = revenue - cost if (revenue is not None and complete) else None
    return {
        "spell_id": recipe["spell_id"], "name": recipe["name"], "profession": recipe["profession"],
        "recorded": bool(recipe.get("captured")),
        "skill": recipe["skill"], "output_item_id": out_id,
        "output_name": names.get(out_id, recipe["name"]), "crafts": crafts, "units": units,
        "craft_cost": cost if complete else None, "partial_cost": cost if not complete else None,
        "unit_cost": round(cost / units) if complete else None,
        "missing": missing, "estimated": estimated, "reagents": reagents,
        "sell_price": sell, "sell_listed": book.ask(out_id) is not None, "output_supply": book.supply(out_id),
        "revenue_after_cut": revenue, "profit": profit,
        "roi": round(profit / cost * 100, 1) if (profit is not None and cost) else None,
        "max_crafts": max_crafts,
    }


def price_recipes(session: Session, realm_id: int, faction: str, rs: list[dict], crafts: int = 1,
                  catalog: Catalog | None = None) -> list[dict]:
    book = Book(session, realm_id, faction, catalog)
    ids = {r["output_item_id"] for r in rs} | {i for r in rs for i in r["reagents"]}
    names = market.item_names(session, ids)
    for r in rs:  # recipe names are better than "Item #123" for outputs never seen on the AH
        if names.get(r["output_item_id"], "").startswith("Item #"):
            names[r["output_item_id"]] = r["name"]
    return [price_recipe(r, crafts, book, names) for r in rs]
