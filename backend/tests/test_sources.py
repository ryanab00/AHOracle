"""Parser tests. Fixtures are synthetic, written in each addon's real format."""
import cbor2

from ahoracle.sources import Context, read_file, source_for
from ahoracle.sources.auctionator import SCAN_DAY_0_UTC
from ahoracle.sources.aux_addon import parse_history_entry
from ahoracle.sources.luasv import loads, read_variables

DAY = 86400


def _write(tmp_path, name, content: bytes | str):
    p = tmp_path / name
    p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return p


def _lua_quote(raw: bytes) -> bytes:
    """Escape bytes the way WoW writes strings into SavedVariables."""
    out = bytearray(b'"')
    for b in raw:
        if b == 0x5C:
            out += b"\\\\"
        elif b == 0x22:
            out += b'\\"'
        elif b == 0x0A:
            out += b"\\n"
        elif b == 0x0D:
            out += b"\\r"
        elif b == 0x00:
            out += b"\\000"
        else:
            out.append(b)
    return bytes(out + b'"')


# ─── Lua SavedVariables reader ───────────────────────────────────────────

def test_luasv_values():
    v = loads('{ ["a"] = 1, b = -2.5, [3] = true, "x", { nil }, ["s"] = "q\\"\\n\\065" }')
    assert v["a"] == 1 and v["b"] == -2.5 and v[3] is True
    assert v[1] == "x" and v["s"] == 'q"\nA'
    assert loads("{ 1, 2, 3 }") == [1, 2, 3]


def test_luasv_binary_roundtrip(tmp_path):
    raw = bytes(range(256))
    p = _write(tmp_path, "X.lua", b"FOO = " + _lua_quote(raw) + b"\nBAR = 1\n")
    got = read_variables(p)
    assert got["FOO"].encode("utf-8", "surrogateescape") == raw and got["BAR"] == 1
    assert read_variables(p, {"BAR"}) == {"BAR": 1}


# ─── AHOracle addon ──────────────────────────────────────────────────────

AHORACLE_V2 = """
AHOracleDB = {
    ["version"] = 2,
    ["scans"] = {
        ["Doomhowl|Horde"] = {
            ["scan_timestamp"] = 1795189160, ["faction"] = "Horde", ["realm"] = "Doomhowl",
            ["region"] = "US", ["interface"] = 11507, ["season"] = 12, ["hardcore"] = true,
            ["addon_version"] = "1.4.0", ["zone"] = "Orgrimmar",
            ["listings"] = {
                { ["item_id"] = 13463, ["item_name"] = "Dreamfoil", ["seller"] = "Thrall",
                  ["stack_size"] = 20, ["unit_buyout_price"] = 4500, ["time_left"] = 4 },
                { ["item_id"] = 0, ["stack_size"] = 1, ["unit_buyout_price"] = 1 },
            },
        },
    },
    ["fragments"] = {
        ["Doomhowl|Horde"] = { ["listings"] = {
            { ["item_id"] = 2447, ["stack_size"] = 5, ["unit_buyout_price"] = 60, ["observed_at"] = 1795189000 },
            { ["item_id"] = 2447, ["stack_size"] = 2, ["unit_buyout_price"] = 50, ["observed_at"] = 1795189100 },
        } },
    },
}
"""

AHORACLE_V1 = """
AHOracleDB = { ["scans"] = { ["Horde"] = { ["scan_timestamp"] = 1795000000, ["listings"] = {
    { ["item_id"] = 2447, ["stack_size"] = 5, ["unit_buyout_price"] = 50, ["duration_hours"] = 24 },
} } } }
"""


def test_ahoracle_v2_scans_and_fragments(tmp_path):
    recs = read_file(_write(tmp_path, "AHOracle.lua", AHORACLE_V2))
    scan = next(r for r in recs if r["kind"] == "scan")
    assert scan["realm"] == {"region": "US", "name": "Doomhowl"} and scan["faction"] == "Horde"
    assert scan["client"]["season"] == 12 and scan["client"]["hardcore"] is True
    assert len(scan["listings"]) == 1 and scan["listings"][0]["time_left"] == 4

    frag = next(r for r in recs if r["kind"] == "prices")
    assert frag["source"] == "ahoracle-fragment"
    assert frag["observations"] == [{"item_id": 2447, "day": 1795189000 // DAY * DAY,
                                     "min_buyout": 50, "quantity": None}]


def test_ahoracle_v1_needs_realm(tmp_path):
    p = _write(tmp_path, "AHOracle.lua", AHORACLE_V1)
    assert read_file(p) == []
    [scan] = read_file(p, Context(region="US", realm="Doomhowl"))
    assert scan["realm"] == {"region": "US", "name": "Doomhowl"}
    assert scan["listings"][0]["time_left"] == 0  # v1 durations were wrong; ignored


# ─── AHDB ────────────────────────────────────────────────────────────────

AHDB = """
AuctionDBSaved = {
    ["itemDB_2"] = { ["i13463"] = "|cff1eff00|Hitem:13463::::::::60:::::|h[Dreamfoil]|h|r", ["_count_"] = 1 },
    ["ah"] = { {
        ["realm"] = "Doomhowl", ["faction"] = "Horde", ["ts"] = 1795189160,
        ["data"] = "i13463!Thrall/4,20,1000,90000&3,5,10,1!/2,1,1,500",
    } },
}
"""


def test_ahdb(tmp_path):
    [scan] = read_file(_write(tmp_path, "AuctionDB.lua", AHDB), Context(region="EU"))
    assert scan["realm"] == {"region": "EU", "name": "Doomhowl"}
    ls = scan["listings"]
    # 90000/20 = 4500 each; the 1c buyout on a stack of 5 rounds to 0 and is dropped.
    assert [(l["seller"], l["stack_size"], l["unit_buyout_price"]) for l in ls] == \
        [("Thrall", 20, 4500), ("Unknown", 1, 500)]
    assert ls[0]["item_name"] == "Dreamfoil" and ls[0]["time_left"] == 4


# ─── aux ─────────────────────────────────────────────────────────────────

def test_aux_history_entry():
    assert parse_history_entry("1793685600#300#395@1792558800;40414@1792040400") == [
        (1793685600, 300), (1792558800, 395), (1792040400, 40414)]
    assert parse_history_entry("1793685600##63@1792386000") == [(1792386000, 63)]


AUX = """
aux = {
    ["faction"] = {
        ["Doomhowl|Horde"] = { ["history"] = {
            ["13463:0"] = "1795219200#1500#1800@1795132800;1700@1795046400",
            ["15502:1017"] = "1795219200#99999#",
        } },
        ["Mankrik|Horde"] = { ["history"] = {} },
    },
}
"""


def test_aux(tmp_path):
    [rec] = read_file(_write(tmp_path, "aux-addon.lua", AUX), Context(region="US"))
    assert rec["source"] == "aux" and rec["realm"]["name"] == "Doomhowl" and rec["faction"] == "Horde"
    # Each value belongs to the day *ending* at its timestamp (local midnight).
    by_day = {o["day"]: o["min_buyout"] for o in rec["observations"]}
    assert by_day == {1795219200 - DAY: 1500, 1795132800 - DAY: 1800, 1795046400 - DAY: 1700}
    assert all(o["item_id"] == 13463 for o in rec["observations"])  # suffix item skipped


# ─── Auctionator ─────────────────────────────────────────────────────────

def test_auctionator_cbor_and_table(tmp_path):
    day = 2488
    # WoW encodes Lua strings as CBOR byte strings.
    horde = cbor2.dumps({
        b"13463": {b"m": 1800, b"h": {b"2488": 2000, b"2487": 1900}, b"l": {b"2488": 1800},
                   b"a": {b"2488": 381}},
        b"gr:15502:of the Monkey": {b"m": 1, b"h": {b"2488": 1}, b"l": []},
    })
    content = (b'AUCTIONATOR_PRICE_DATABASE = {\n["__dbversion"] = 8,\n'
               b'["Doomhowl Horde"] = ' + _lua_quote(horde) + b',\n'
               b'["Defias Pillager Alliance"] = { ["2447"] = { ["m"] = 5, ["h"] = { ["2488"] = 5 }, ["l"] = {} } },\n'
               b'}\n')
    recs = read_file(_write(tmp_path, "Auctionator.lua", content), Context(region="US"))
    by_realm = {(r["realm"]["name"], r["faction"]): r for r in recs}

    horde_obs = sorted((o["day"], o["min_buyout"], o["quantity"])
                       for o in by_realm[("Doomhowl", "Horde")]["observations"])
    # Day 2488 low is l (1800); day 2487 has no l, so its low equals h (1900).
    assert horde_obs == [(SCAN_DAY_0_UTC + 2487 * DAY, 1900, None),
                         (SCAN_DAY_0_UTC + day * DAY, 1800, 381)]
    assert by_realm[("Defias Pillager", "Alliance")]["observations"][0]["min_buyout"] == 5


def test_registry():
    assert source_for("C:/x/SavedVariables/Auctionator.lua").name == "auctionator"
    assert source_for("aux-addon.lua").name == "aux"
    assert source_for("TradeSkillMaster.lua") is None
