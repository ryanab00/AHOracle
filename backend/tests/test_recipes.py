"""Recorded recipes, per-flavor recipe catalogs, connected realms, Forever detection."""
from sqlalchemy import select

from ahoracle import crafting
from ahoracle.models import CapturedRecipe, DimRealm, LiveAuctionBook
from ahoracle.pipeline import ingest_recipes, ingest_scan
from ahoracle.realms import derive_flavor, find_realm, get_or_create_realm
from ahoracle.sources import Context, read_file

from conftest import make_scan

FOREVER = {"interface": 16001, "season": 0, "hardcore": False}

ADDON_FILE = """
AHOracleDB = {
  ["version"] = 2,
  ["scans"] = {
    ["Whitemane|Horde"] = {
      ["scan_timestamp"] = 1795900000, ["faction"] = "Horde", ["realm"] = "Whitemane",
      ["region"] = "US", ["interface"] = 11507, ["season"] = 0, ["hardcore"] = false,
      ["connected"] = { "Fairbanks", "Blaumeux" },
      ["listings"] = { { ["item_id"] = 13463, ["stack_size"] = 5, ["unit_buyout_price"] = 2000,
                         ["seller"] = "Bob", ["time_left"] = 4 } },
    },
  },
  ["recipes"] = {
    ["16001|0"] = {
      ["interface"] = 16001, ["season"] = 0, ["hardcore"] = false,
      ["list"] = {
        ["Alchemy:Elixir of the Mongoose"] = {
          ["name"] = "Elixir of the Mongoose", ["profession"] = "Alchemy", ["spell_id"] = 17571,
          ["output_item_id"] = 13452, ["made_min"] = 1, ["made_max"] = 1,
          ["reagents"] = { { 13465, 3 }, { 8831, 1 }, { 8925, 1 } }, ["seen_at"] = 1795900000,
        },
        ["Enchanting:Enchant Boots - Agility"] = {
          ["name"] = "Enchant Boots - Agility", ["profession"] = "Enchanting",
          ["reagents"] = { { 11176, 3 } }, ["seen_at"] = 1795900000,
        },
        ["Alchemy:Broken"] = { ["name"] = "Broken", ["profession"] = "Alchemy", ["reagents"] = { } },
      },
    },
  },
}
"""


def test_forever_flavor_from_interface():
    assert derive_flavor(16001, 0, False) == "forever"
    assert derive_flavor(11507, 0, False) == "era"
    assert derive_flavor(11507, 12, True) == "anniversary"


def test_addon_file_yields_recipes_and_connected_realms(tmp_path):
    p = tmp_path / "AHOracle.lua"
    p.write_text(ADDON_FILE, encoding="utf-8")
    recs = list(read_file(p, Context(region="US")))
    scan = next(r for r in recs if r["kind"] == "scan")
    assert scan["realm"]["connected"] == ["Fairbanks", "Blaumeux"]
    [batch] = [r for r in recs if r["kind"] == "recipes"]
    assert batch["client"]["interface"] == 16001
    names = sorted(r["name"] for r in batch["recipes"])
    assert names == ["Elixir of the Mongoose", "Enchant Boots - Agility"]  # "Broken" has no reagents
    mongoose = next(r for r in batch["recipes"] if r["output_item_id"] == 13452)
    assert mongoose["reagents"] == {13465: 3, 8831: 1, 8925: 1}


def _mongoose(reagents):
    return {"name": "Elixir of the Mongoose", "profession": "Alchemy", "spell_id": 17571,
            "output_item_id": 13452, "made_min": 1, "made_max": 1, "reagents": reagents,
            "seen_at": 1795900000}


def test_recorded_recipe_overrides_bundled_for_its_flavor_only(session):
    bundled = crafting.recipes_by_output()[13452]
    r = ingest_recipes(session, {"client": FOREVER, "recipes": [_mongoose({13465: 3, 8831: 1})]})
    assert r == {"flavor": "forever", "recipes": 1, "new": 1}
    session.commit()

    forever = crafting.catalog(session, "forever").by_output[13452]
    assert forever["reagents"] == {13465: 3, 8831: 1} and forever["captured"]
    assert forever["skill"] == bundled["skill"]           # kept from the bundled recipe
    assert crafting.catalog(session, "era").by_output[13452]["reagents"] == bundled["reagents"]
    # Only one Mongoose recipe in the Forever catalog (the bundled one was replaced).
    assert sum(1 for x in crafting.catalog(session, "forever").recipes.values()
               if x["output_item_id"] == 13452) == 1

    # Re-reporting is idempotent and keeps first_seen; a changed recipe updates.
    r = ingest_recipes(session, {"client": FOREVER, "recipes": [_mongoose({13465: 2})]}, now=1795990000)
    assert r["new"] == 0
    row = session.scalar(select(CapturedRecipe))
    assert row.first_seen == 1795900000 and row.reagents == '{"13465": 2}'


def test_new_recipe_is_priced(session):
    realm = get_or_create_realm(session, "US", "Foreverland", "forever")
    session.add_all([
        LiveAuctionBook(realm_id=realm.realm_id, faction="Horde", item_id=990001, seller="a",
                        stack_size=10, unit_buyout_price=100, time_left=4, scan_timestamp=1),
        LiveAuctionBook(realm_id=realm.realm_id, faction="Horde", item_id=990002, seller="a",
                        stack_size=1, unit_buyout_price=5000, time_left=4, scan_timestamp=1),
    ])
    ingest_recipes(session, {"client": FOREVER, "recipes": [{
        "name": "Skyborne Draught", "profession": "Alchemy", "output_item_id": 990002,
        "made_min": 1, "reagents": {990001: 4}, "seen_at": 1}]})
    session.commit()
    cat = crafting.catalog(session, "forever")
    recipe = cat.by_output[990002]
    assert recipe["spell_id"] < 0  # no spell id recorded: synthetic id
    [priced] = crafting.price_recipes(session, realm.realm_id, "Horde", [recipe], 1, cat)
    assert priced["craft_cost"] == 400 and priced["recorded"]
    assert priced["profit"] == int(5000 * 0.95) - 400


def test_connected_realms_share_one_market(session):
    s1 = make_scan(1795900000, [(13463, "Bob", 5, 2000, 4)], realm="Mankrik")
    s1["realm"]["connected"] = ["Pagle", "Westfall"]
    r1 = ingest_scan(session, s1, now=1795900000)
    assert r1["realm"] == "US-Mankrik"
    # A later scan from a connected realm (no connected list) files under Mankrik.
    s2 = make_scan(1795903600, [(13463, "Bob", 5, 1900, 4)], realm="Pagle")
    assert ingest_scan(session, s2, now=1795903600)["realm"] == "US-Mankrik"
    session.commit()

    assert find_realm(session, "US", "pagle").name == "Mankrik"
    rows = {r.name: r.market_realm_id for r in session.scalars(select(DimRealm))}
    market = find_realm(session, "US", "mankrik").realm_id
    assert rows.pop("Mankrik") is None and set(rows.values()) == {market}
    assert {"Pagle", "Westfall"} <= rows.keys()


def test_consumables_scope_role_and_level(session):
    from ahoracle import crafting
    from ahoracle.models import DimItem
    from ahoracle.realms import get_or_create_realm
    realm = get_or_create_realm(session, "US", "Testrealm", "era")
    session.add(DimItem(item_id=13446, item_name="Major Healing Potion", required_level=45))
    session.flush()
    raid = crafting.consumables(session, realm.realm_id, "Horde", "era")
    assert {r["output_item_id"] for r in raid} == set(crafting.RAID_CONSUMABLES) & {
        r["output_item_id"] for r in crafting.recipes().values()}
    mhp = next(r for r in raid if r["output_item_id"] == 13446)
    assert (mhp["type"], mhp["required_level"], mhp["level_estimated"]) == ("potion", 45, False)
    casters = crafting.consumables(session, realm.realm_id, "Horde", "era", role="caster")
    ids = {r["output_item_id"] for r in casters}
    assert 13454 in ids and 13452 not in ids and 13446 in ids      # GAE yes, Mongoose no, "all" yes
    low = crafting.consumables(session, realm.realm_id, "Horde", "era", scope="leveling", max_level=20)
    assert low and all(r["required_level"] <= 20 and not r["raid"] for r in low)
    assert {r["type"] for r in low} >= {"potion", "food", "bandage"}
    assert not any(r["name"].startswith("Transmute") for r in
                   crafting.consumables(session, realm.realm_id, "Horde", "era", scope="all"))
