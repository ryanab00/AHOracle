"""Cheapest way to level a crafting profession from one skill to another.

Skill-up chance (Classic): a recipe is orange (always skills up) from its
first threshold, then yellow, green, and grey (never) at the last. Between
yellow and grey the chance falls linearly: (grey - skill) / (grey - yellow).

At each skill point the planner picks the recipe with the lowest expected
cost per point, craft cost / chance (optionally net of what the crafted item
sells for). Points are independent, so per point that's the optimum; the
plan is then priced again with the full quantities, so thin AH supply shows
up as higher cost. Recipes learned from an item (vendor or drop) are left
out unless asked for, and then their item's price is added once.
"""
from __future__ import annotations

import math

from sqlalchemy.orm import Session

from . import market
from .crafting import AH_CUT, Book, catalog, cheapest, price_recipe

# Enchanting levels mostly through enchants on gear, which make no item and
# aren't in the recipe data; Mining levels from nodes.
UNPLANNABLE = {"Enchanting", "Mining"}
PLAN_CRAFTS = 20          # quantity used to compare recipes' unit costs


def chance(recipe: dict, skill: int) -> float:
    d = recipe.get("difficulty")
    if not d or len(d) < 4:
        return 0.0 if skill >= recipe["skill"] + 40 else 1.0 if skill >= recipe["skill"] else 0.0
    orange, yellow, _, grey = d
    if skill < max(orange, recipe["skill"]) or skill >= grey:
        return 0.0
    if skill < yellow:
        return 1.0
    return (grey - skill) / (grey - yellow)


def plan(session: Session, realm_id: int, faction: str, flavor: str, profession: str,
         start: int = 1, target: int = 300, resale: bool = False, recipe_items: bool = False) -> dict:
    cat = catalog(session, flavor)
    book = Book(session, realm_id, faction, cat)
    cut = AH_CUT.get(faction, 0.05)
    pool = [r for r in cat.recipes.values() if r["profession"] == profession
            and (recipe_items or not r.get("recipe_item_id"))]
    names = market.item_names(session, {r["output_item_id"] for r in pool} | {i for r in pool for i in r["reagents"]}
                              | {r["recipe_item_id"] for r in pool if r.get("recipe_item_id")})
    for r in pool:   # recipe names beat "Item #123" for outputs never seen on the AH
        if names.get(r["output_item_id"], "").startswith("Item #"):
            names[r["output_item_id"]] = r["name"]

    # Per-craft cost of each recipe at a modest quantity, net of resale if asked.
    unit: dict[int, float] = {}
    for r in pool:
        cost, ok = 0, True
        for rid, per in r["reagents"].items():
            c = cheapest(rid, per * PLAN_CRAFTS, book)
            if c["cost"] is None:
                ok = False
                break
            cost += c["cost"]
        if not ok:
            continue
        per_craft = cost / PLAN_CRAFTS
        if resale:
            sell = book.ask(r["output_item_id"]) or book.recent.get(r["output_item_id"])
            if sell:
                per_craft = max(0.0, per_craft - sell * r["output_qty"] * (1 - cut))
        unit[r["spell_id"]] = per_craft

    steps, gaps = [], []
    for s in range(start, target):
        best = None
        for r in pool:
            if r["spell_id"] not in unit:
                continue
            p = chance(r, s)
            if p <= 0:
                continue
            per_point = unit[r["spell_id"]] / p
            if best is None or per_point < best[0]:
                best = (per_point, r, 1 / p)
        if best is None:
            gaps.append(s)
            continue
        _, r, crafts = best
        if steps and steps[-1]["recipe"] is r and steps[-1]["to"] == s:
            steps[-1]["to"] = s + 1
            steps[-1]["expected"] += crafts
        else:
            steps.append({"recipe": r, "from": s, "to": s + 1, "expected": crafts})

    out_steps, total, shopping, learned = [], 0, {}, set()
    for st in steps:
        r = st["recipe"]
        n = max(1, math.ceil(st["expected"]))
        priced = price_recipe(r, n, book, names)
        cost = priced["craft_cost"] if priced["craft_cost"] is not None else priced["partial_cost"] or 0
        learn = None
        if r.get("recipe_item_id") and r["spell_id"] not in learned:
            learned.add(r["spell_id"])
            c = cheapest(r["recipe_item_id"], 1, book)
            learn = {"item_id": r["recipe_item_id"], "name": names.get(r["recipe_item_id"]),
                     "cost": c["cost"], "source": c["source"]}
            cost += c["cost"] or 0
        resale_value = None
        if resale and priced["sell_price"]:
            resale_value = int(priced["sell_price"] * priced["units"] * (1 - cut))
        total += cost - (resale_value or 0)
        for g in priced["reagents"]:
            item = shopping.setdefault(g["item_id"], {"item_id": g["item_id"], "name": g["name"], "qty": 0,
                                                      "cost": 0, "source": g["source"]})
            item["qty"] += g["qty"]
            item["cost"] += g["cost"] or 0
        out_steps.append({
            "from": st["from"], "to": st["to"], "spell_id": r["spell_id"], "recipe": r["name"],
            "output_item_id": r["output_item_id"], "output_name": priced["output_name"],
            "crafts": n, "cost": cost, "resale": resale_value, "learn": learn,
            "difficulty": r.get("difficulty"), "missing": priced["missing"], "estimated": priced["estimated"],
        })
    return {
        "profession": profession, "faction": faction, "start": start, "target": target,
        "resale": resale, "recipe_items": recipe_items, "total_cost": total,
        "steps": out_steps, "gaps": _ranges(gaps),
        "shopping": sorted(shopping.values(), key=lambda x: -x["cost"]),
        "note": "Trainer skill caps: Journeyman at 75, Expert at 150, Artisan at 225 (learned from trainers).",
    }


def _ranges(points: list[int]) -> list[list[int]]:
    out = []
    for p in points:
        if out and out[-1][1] == p - 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    return out
