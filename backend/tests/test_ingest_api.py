import gzip
import json
import time

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ahoracle.api.deps import engine
from ahoracle.api.main import app
from ahoracle.auth import create_contributor
from conftest import make_scan


def _key(name="tester"):
    with Session(engine) as s:
        _, key = create_contributor(s, name)
        s.commit()
    return key


def test_ingest_requires_key():
    with TestClient(app) as c:
        assert c.post("/v1/ingest", json={"scans": []}).status_code == 401
        assert c.post("/v1/ingest", json={}, headers={"X-API-Key": "aho_nope"}).status_code == 401


def test_ingest_accepts_gzip_and_serves_realm():
    with TestClient(app) as c:
        key = _key()
        now = int(time.time())
        body = {"scans": [make_scan(now - 60, [(13463, "A", 20, 100, 4)], realm="Nightslayer")]}
        r = c.post("/v1/ingest", content=gzip.compress(json.dumps(body).encode()),
                   headers={"X-API-Key": key, "Content-Encoding": "gzip",
                            "Content-Type": "application/json"})
        assert r.status_code == 200, r.text
        assert r.json()["results"][0]["status"] == "accepted"

        realms = c.get("/realms").json()
        assert any(x["slug"] == "nightslayer" for x in realms)
        h = c.get("/items/13463/history", params={"region": "US", "realm": "nightslayer"}).json()
        assert h["item"]["item_name"] == "Item 13463"
        assert h["listings"][0]["unit_buyout_price"] == 100


def test_ingest_rejects_bad_scans():
    with TestClient(app) as c:
        key = _key("bad")
        now = int(time.time())
        body = {"scans": [
            make_scan(now + 3600, [(1, "A", 1, 10, 4)]),            # future
            make_scan(now - 30 * 86400, [(1, "A", 1, 10, 4)]),       # stale
            make_scan(now, [(1, "A", 1, 10, 4)], region="XX"),       # bad region
        ]}
        res = c.post("/v1/ingest", json=body, headers={"X-API-Key": key}).json()["results"]
        assert [x["status"] for x in res] == ["rejected"] * 3

        bad = make_scan(now, [(1, "A", 5000, 10, 4)])               # stack > 1000
        assert c.post("/v1/ingest", json={"scans": [bad]},
                      headers={"X-API-Key": key}).status_code == 422


def test_ingest_price_points():
    with TestClient(app) as c:
        key = _key("prices")
        day = int(time.time()) // 86400 * 86400 - 3 * 86400
        body = {"prices": [{
            "source": "auctionator", "realm": {"region": "US", "name": "Thunderfury"},
            "faction": "Alliance",
            "observations": [{"item_id": 2447, "day": day + 123, "min_buyout": 50, "quantity": 9},
                             {"item_id": 2447, "day": 1_000_000_000, "min_buyout": 50}],  # too old
        }]}
        r = c.post("/v1/ingest", json=body, headers={"X-API-Key": key})
        assert r.status_code == 200, r.text
        [res] = r.json()["results"]
        assert res["status"] == "accepted" and res["written"] == 1 and res["first_day"] == day

        h = c.get("/items/2447/history", params={"region": "US", "realm": "thunderfury"}).json()
        [point] = h["history"]
        assert point["AlliancePrice"] == 50 and point["AllianceSource"] == "auctionator"

        assert c.post("/v1/ingest", json={}, headers={"X-API-Key": key}).status_code == 422
        bad = {"prices": [{**body["prices"][0], "source": "Bad Source!"}]}
        assert c.post("/v1/ingest", json=bad, headers={"X-API-Key": key}).status_code == 422


def test_unknown_realm_404():
    with TestClient(app) as c:
        assert c.get("/auctions", params={"realm": "no-such-realm"}).status_code == 404


def test_ingest_recipes_and_connected_realms():
    with TestClient(app) as c:
        key = _key("recipes")
        now = int(time.time())
        scan = make_scan(now - 60, [(13463, "A", 20, 100, 4)], realm="Skyhold")
        scan["realm"]["connected"] = ["Cloudrest"]
        body = {
            "scans": [scan],
            "recipes": [{"client": {"interface": 16001, "season": 0},
                         "recipes": [{"name": "Skyborne Tonic", "profession": "Alchemy",
                                      "output_item_id": 990010, "reagents": {"13463": 2}}]}],
        }
        r = c.post("/v1/ingest", json=body, headers={"X-API-Key": key})
        assert r.status_code == 200, r.text
        res = r.json()["results"]
        assert res[0] == {"flavor": "forever", "recipes": 1, "new": 1, "kind": "recipes", "status": "accepted"}
        assert res[1]["status"] == "accepted"
        realms = {x["slug"]: x for x in c.get("/realms").json()}
        assert realms["skyhold"]["connected"] == ["Cloudrest"] and "cloudrest" not in realms

        bad = {"recipes": [{"recipes": [{"name": "x", "profession": "y", "reagents": {"1": 0}}]}]}
        assert c.post("/v1/ingest", json=bad, headers={"X-API-Key": key}).status_code == 422
