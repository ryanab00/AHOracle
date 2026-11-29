"""Analyst tests: the real SDK Tool Runner against a scripted fake Messages API.

No network and no API spend: httpx2.MockTransport answers /v1/messages with
canned responses and records every request the SDK sends.
"""
import json
import time

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ahoracle import pipeline
from ahoracle.analyst import ask
from ahoracle.analyst.agent import FALLBACK_MODELS, MODEL, _history_messages
from ahoracle.api.analyst_routes import _RateLimiter, get_client
from ahoracle.models import DimItem, DimRealm
from conftest import make_scan


def _msg(content, stop="tool_use", n=0):
    return {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": MODEL,
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20,
                      "cache_read_input_tokens": 80 if n else 0, "cache_creation_input_tokens": 0 if n else 80}}


def _tool(name, args, i):
    return {"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": args}


class FakeAPI:
    """Replays scripted responses; records each request body and headers."""
    def __init__(self, script):
        self.script, self.requests = list(script), []

    def __call__(self, request: httpx2.Request):
        self.requests.append({"body": json.loads(request.content), "headers": dict(request.headers)})
        return httpx2.Response(200, json=self.script.pop(0))

    def client(self):
        return anthropic.Anthropic(api_key="test-key", max_retries=0,
                                   http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self)))


@pytest.fixture
def realm(session):
    now = int(time.time())
    pipeline.ingest_scan(session, make_scan(now - 3600, [
        (13463, "A", 20, 1500, 4), (13463, "B", 20, 1700, 4), (13463, "C", 5, 2500, 4),
    ]), now=now)
    session.get(DimItem, 13463).item_name = "Dreamfoil"
    session.add(DimItem(item_id=13510, item_name="Flask of the Titans"))
    session.commit()
    return session.scalar(select(DimRealm))


def test_tool_loop_runs_tools_and_returns_answer(session, realm):
    api = FakeAPI([
        _msg([_tool("search_items", {"query": "dreamfoil"}, 1)], n=0),
        # Parallel calls in one turn.
        _msg([_tool("get_buy_cost", {"item_id": 13463, "quantity": 30}, 2),
              _tool("get_quotes", {"item_ids": [13463]}, 3)], n=1),
        _msg([{"type": "text", "text": "Buying 30 Dreamfoil costs 6g 40s 0c."}], stop="end_turn", n=2),
    ])
    r = ask("How much for 30 dreamfoil?", session, realm, "Horde", client=api.client())

    assert r.answer == "Buying 30 Dreamfoil costs 6g 40s 0c."
    assert [c["name"] for c in r.tool_calls] == ["search_items", "get_buy_cost", "get_quotes"]
    assert all(c["ok"] for c in r.tool_calls)
    assert r.usage["model_turns"] == 3 and r.usage["cache_read_input_tokens"] == 160

    first = api.requests[0]
    assert first["body"]["model"] == MODEL
    assert first["body"].get("fallbacks") == ("default" if MODEL in FALLBACK_MODELS else None)
    if MODEL in FALLBACK_MODELS:
        assert "server-side-fallback-2026-07-01" in first["headers"]["anthropic-beta"]
    assert first["body"]["cache_control"] == {"type": "ephemeral"}
    assert "Doomhowl" in first["body"]["messages"][0]["content"]          # context line
    assert {t["name"] for t in first["body"]["tools"]} >= {"search_items", "get_buy_cost", "get_craft_cost"}

    # Tool results went back to the model: both parallel results in ONE user message.
    second = api.requests[1]["body"]["messages"]
    assert "Dreamfoil" in json.dumps(second[-1]["content"])
    third = api.requests[2]["body"]["messages"][-1]
    results = {b["tool_use_id"]: b for b in third["content"]}
    assert set(results) == {"toolu_2", "toolu_3"}
    buy = json.loads(results["toolu_2"]["content"][0]["text"] if isinstance(results["toolu_2"]["content"], list)
                     else results["toolu_2"]["content"])
    # 30 units: whole stacks of 20 @15s and 20 @17s -> 40 units, 6g 40s.
    assert buy["units_bought"] == 40 and buy["total_cost_gold"] == "6g 40s 0c"


def test_tool_errors_go_back_to_the_model(session, realm):
    api = FakeAPI([
        _msg([_tool("get_index", {"key": "gems"}, 1)]),
        _msg([{"type": "text", "text": "There's no gems index."}], stop="end_turn", n=1),
    ])
    r = ask("gems index?", session, realm, "Horde", client=api.client())
    result = api.requests[1]["body"]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "Unknown index" in json.dumps(result["content"])
    assert r.tool_calls == [{"name": "get_index", "input": {"key": "gems", "faction": ""}, "ok": False}]


def test_refusal_and_running_out_of_steps(session, realm):
    api = FakeAPI([_msg([], stop="refusal")])
    assert "can't help" in ask("x", session, realm, "Horde", client=api.client()).answer

    from ahoracle.analyst import agent
    loop = [_msg([_tool("get_market_overview", {}, i)], n=i) for i in range(agent.MAX_ITERATIONS)]
    r = ask("loop forever", session, realm, "Horde", client=FakeAPI(loop).client())
    assert r.stop_reason == "tool_use" and "ran out of steps" in r.answer


def test_history_is_cleaned():
    h = [{"role": "assistant", "content": "orphan"}, {"role": "user", "content": "a"},
         {"role": "user", "content": "b"}, {"role": "assistant", "content": "c"},
         {"role": "system", "content": "ignored"}, {"role": "user", "content": "trailing"}]
    assert _history_messages(h) == [{"role": "user", "content": "a\n\nb"}, {"role": "assistant", "content": "c"}]


def test_rate_limiter():
    rl = _RateLimiter()
    from ahoracle.api import analyst_routes
    for _ in range(analyst_routes.PER_IP_PER_HOUR):
        assert rl.check("1.2.3.4", now=1000) is None
    assert "per hour" in rl.check("1.2.3.4", now=1000)
    assert rl.check("5.6.7.8", now=1000) is None            # other IPs unaffected
    assert rl.check("1.2.3.4", now=1000 + 3601) is None     # window slides


def test_endpoint(monkeypatch):
    from ahoracle.api.deps import engine, init_db
    from ahoracle.api.main import app
    init_db()
    with Session(engine) as s:
        pipeline.ingest_scan(s, make_scan(int(time.time()) - 60, [(13463, "A", 20, 1500, 4)], realm="Analyst Realm"))
        s.commit()

    api = FakeAPI([_msg([{"type": "text", "text": "Dreamfoil is 15s."}], stop="end_turn")])
    app.dependency_overrides[get_client] = api.client
    try:
        with TestClient(app) as c:
            r = c.post("/v1/analyst", params={"region": "US", "realm": "analyst-realm"},
                       json={"question": "price of dreamfoil?", "faction": "Horde"})
            assert r.status_code == 200, r.text
            assert r.json()["answer"] == "Dreamfoil is 15s." and r.json()["realm"] == "US-Analyst Realm"
            assert c.post("/v1/analyst", json={"question": "x"}).status_code == 422   # too short

            # No credentials configured -> clear 503, not a 500.
            app.dependency_overrides[get_client] = lambda: anthropic.Anthropic(api_key=None, auth_token=None)
            monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
            r = c.post("/v1/analyst", params={"region": "US", "realm": "analyst-realm"},
                       json={"question": "price of dreamfoil?"})
            assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]

            monkeypatch.setenv("AHORACLE_ANALYST", "off")
            assert c.post("/v1/analyst", json={"question": "hello there"}).status_code == 503
    finally:
        app.dependency_overrides.clear()
