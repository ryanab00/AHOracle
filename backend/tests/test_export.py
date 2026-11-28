from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from ahoracle import pipeline
from ahoracle.addon_data import (
    DATA_FILE, client_dir_of, realms_from_results, update_installed_addons,
)
from ahoracle.export import addon_data_lua, realm_export
from ahoracle.models import DimRealm
from ahoracle.sources.luasv import read_variables
from conftest import make_scan

DAY = 86400
T0 = 1_795_000_000 - (1_795_000_000 % DAY) + 3600


def _seed(session):
    pipeline.ingest_prices(session, {
        "kind": "prices", "source": "aux", "realm": {"region": "US", "name": "Doomhowl"},
        "faction": "Horde",
        "observations": [{"item_id": 13463, "day": (T0 // DAY - 3) * DAY, "min_buyout": 1000, "quantity": 5}],
    }, now=T0)
    pipeline.ingest_scan(session, make_scan(T0, [(13463, "A", 20, 1200, 4), (2447, "B", 5, 50, 4)]), now=T0)
    pipeline.ingest_scan(session, make_scan(T0 + 600, [(2447, "B", 5, 50, 4)]), now=T0 + 600)
    session.commit()
    return session.scalar(select(DimRealm))


def test_realm_export(session):
    realm = _seed(session)
    e = realm_export(session, realm, now=T0 + 700)
    horde = e["factions"]["Horde"]
    assert horde["last_scan"] == T0 + 600
    market, min_buyout, avg7, sold14, day = horde["items"][13463]
    assert (market, min_buyout, sold14, day) == (1200, 1200, 20, (T0 // DAY) * DAY)
    assert avg7 == (1000 + 1200) // 2   # the aux day and the scan day
    assert "Alliance" not in e["factions"]


def test_addon_data_roundtrips_through_lua(session, tmp_path):
    realm = _seed(session)
    text = addon_data_lua([realm_export(session, realm, now=T0)], source='local "test"\n', now=T0)
    p = tmp_path / DATA_FILE
    p.write_text(text, encoding="utf-8")
    data = read_variables(p)["AHOracleData"]
    assert data["source"] == 'local "test"\n'
    item = data["realms"]["US-Doomhowl"]["factions"]["Horde"]["items"][13463]
    assert item[0] == 1200


def test_update_installed_addons_writes_only_where_installed(tmp_path, monkeypatch):
    from ahoracle import addon_data
    installed, bare = tmp_path / "_classic_era_", tmp_path / "_anniversary_"
    addon = installed / "Interface" / "AddOns" / "AHOracle"
    addon.mkdir(parents=True)
    (addon / "AHOracle.toc").write_text("## Interface: 11507\n")
    bare.mkdir()

    fake = [{"region": "US", "realm": "Doomhowl", "slug": "doomhowl", "flavor": "era",
             "generated_at": 1, "factions": {"Horde": {"last_scan": 1, "last_data": 1, "items": {1: [5, 5, 5, 0, 1]}}}}]
    monkeypatch.setattr(addon_data, "build_exports", lambda realms, cfg: ("local", fake))
    written = update_installed_addons({installed: {("US", "Doomhowl")}, bare: {("US", "Doomhowl")}}, {},
                                      log=lambda m: None)
    assert written == [addon / DATA_FILE]
    assert "AHOracleData" in read_variables(written[0])


def test_helpers():
    sv = Path("C:/WoW/_classic_era_/WTF/Account/123#1/SavedVariables/aux-addon.lua")
    assert client_dir_of(sv) == Path("C:/WoW/_classic_era_")
    assert client_dir_of(Path("C:/somewhere/aux-addon.lua")) == Path("C:/somewhere")
    assert realms_from_results([{"realm": "US-Doomhowl"}, {"realm": "Doomhowl"}, {}]) == {("US", "Doomhowl")}


def test_export_endpoint():
    from ahoracle.api.main import app
    from ahoracle.api.deps import engine, init_db
    from sqlalchemy.orm import Session
    init_db()
    with Session(engine) as s:
        pipeline.ingest_scan(s, make_scan(T0, [(13463, "A", 20, 1200, 4)], realm="Export Realm"), now=T0)
        s.commit()
    with TestClient(app) as c:
        r = c.get("/v1/realms/US/export-realm/export")
        assert r.status_code == 200
        assert r.json()["factions"]["Horde"]["items"]["13463"][0] == 1200
        assert c.get("/v1/realms/US/nope/export").status_code == 404
