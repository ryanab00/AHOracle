"""AH view: item info from addon scans, and the /auctions filters."""
from ahoracle import pipeline
from ahoracle.models import DimItem
from ahoracle.sources.ahoracle_addon import clean_items
from conftest import make_scan

T0 = 1_795_000_000


def test_clean_items_maps_addon_table():
    items = clean_items({13444: {"q": 1, "lvl": 49, "cls": "Consumable", "sub": "Potion"},
                         "16710": {"q": 3, "lvl": 52, "cls": "Armor", "sub": "Leather", "slot": "INVTYPE_WRIST"},
                         "x": {"q": 1}, 5: "junk"})
    assert {i["item_id"]: (i["quality"], i["required_level"], i["item_class"], i["equip_slot"]) for i in items} == {
        13444: ("Common", 49, "Consumable", None), 16710: ("Rare", 52, "Armor", "INVTYPE_WRIST")}


def _seed(session):
    scan = make_scan(T0, [(13444, "A", 5, 3000, 4), (13444, "B", 5, 3100, 4),
                          (16710, "C", 1, 900000, 4), (2589, "D", 20, 50, 4)], realm="Thunderfury")
    scan["client"]["interface"] = 11509
    scan["items"] = clean_items({
        13444: {"q": 1, "lvl": 45, "cls": "Consumable", "sub": "Potion"},
        16710: {"q": 3, "lvl": 52, "cls": "Armor", "sub": "Leather", "slot": "INVTYPE_WRIST"},
        2589: {"q": 1, "lvl": 0, "cls": "Trade Goods", "sub": "Cloth"},
    })
    pipeline.ingest_scan(session, scan)
    session.commit()


def test_scan_item_info_is_stored(session):
    _seed(session)
    bracers = session.get(DimItem, 16710)
    assert (bracers.quality, bracers.item_class, bracers.item_subclass, bracers.required_level) == (
        "Rare", "Armor", "Leather", 52)
    assert bracers.item_name == "Item 16710"   # names still come from listings


def test_auctions_filters_and_sorts():
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session
    from ahoracle.api.deps import engine
    from ahoracle.api.main import app
    with TestClient(app) as c:
        with Session(engine) as s:
            _seed(s)
        base = {"region": "US", "realm": "whitemane-cluster", "faction": "Horde"}

        def ids(**p):
            r = c.get("/auctions", params={**base, **p})
            assert r.status_code == 200, r.text
            return [i["item_id"] for i in r.json()["items"]]
        assert ids(item_class="Consumable") == [13444]
        assert ids(quality="Rare,Epic") == [16710]
        assert ids(min_level=40, sort="level", order="asc") == [13444, 16710]
        assert ids(max_price=4000, sort="price", order="asc") == [2589, 13444]
        assert ids(sort="name", order="asc") == [13444, 16710, 2589]
        cats = c.get("/auctions/categories", params=base).json()
        assert [x["name"] for x in cats] == ["Armor", "Consumable", "Trade Goods"]
        assert cats[0]["subclasses"] == [{"name": "Leather", "items": 1}]
