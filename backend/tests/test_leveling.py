"""Profession leveling planner."""
from ahoracle import leveling


def r(spell, skill, diff, cost_item, out=None):
    return {"spell_id": spell, "skill": skill, "difficulty": diff, "reagents": {cost_item: 1},
            "output_item_id": out or spell, "output_qty": 1, "profession": "Alchemy", "name": f"R{spell}"}


def test_chance_follows_colors():
    rec = r(1, 1, [1, 30, 45, 60], 9)
    assert leveling.chance(rec, 10) == 1.0                  # orange
    assert leveling.chance(rec, 45) == 0.5                  # halfway from yellow (30) to grey (60)
    assert leveling.chance(rec, 60) == 0.0                  # grey
    assert leveling.chance(r(2, 50, [50, 60, 70, 80], 9), 40) == 0.0   # not learnable yet


def test_plan_picks_cheapest_per_point_and_prices_it(session, monkeypatch):
    from ahoracle import crafting
    from ahoracle.models import LiveAuctionBook
    from ahoracle.realms import get_or_create_realm
    realm = get_or_create_realm(session, "US", "Testrealm", "era")
    # Item 901 costs 10c, 902 costs 100c on the AH.
    for item, price in ((901, 10), (902, 100)):
        session.add(LiveAuctionBook(realm_id=realm.realm_id, faction="Horde", scan_timestamp=1, item_id=item,
                                    seller="S", stack_size=1000, unit_buyout_price=price, time_left=4))
    session.flush()
    cheap = r(1, 1, [1, 20, 30, 40], 901, out=801)        # cheap but goes grey at 40
    dear = r(2, 1, [1, 60, 70, 80], 902, out=802)         # always orange to 60
    learned = {**r(3, 1, [1, 80, 90, 100], 901, out=803), "recipe_item_id": 999}
    cat = crafting.Catalog({1: cheap, 2: dear, 3: learned})
    monkeypatch.setattr(crafting, "catalog", lambda s, f: cat)
    monkeypatch.setattr("ahoracle.leveling.catalog", lambda s, f: cat)
    p = leveling.plan(session, realm.realm_id, "Horde", "era", "Alchemy", 1, 60)
    assert [(s["recipe"], s["from"]) for s in p["steps"]][0] == ("R1", 1)
    # The cheap recipe stays best while 10c / chance < 100c, i.e. until chance drops below 0.1.
    switch = next(s["from"] for s in p["steps"] if s["recipe"] == "R2")
    assert 38 <= switch <= 40
    assert all(s["recipe"] != "R3" for s in p["steps"])   # recipe items excluded by default
    assert p["total_cost"] == sum(s["cost"] for s in p["steps"]) and not p["gaps"]
    with_items = leveling.plan(session, realm.realm_id, "Horde", "era", "Alchemy", 1, 60, recipe_items=True)
    assert any(s["recipe"] == "R3" and s["learn"]["item_id"] == 999 for s in with_items["steps"])
