from ahoracle import parse

V2 = '''
AHOracleDB = {
    ["version"] = 2,
    ["scans"] = {
        ["Doomhowl|Horde"] = {
            ["scan_timestamp"] = 1795189160,
            ["faction"] = "Horde",
            ["realm"] = "Doomhowl",
            ["region"] = "US",
            ["interface"] = 11507,
            ["season"] = 12,
            ["hardcore"] = true,
            ["addon_version"] = "1.4.0",
            ["zone"] = "Orgrimmar",
            ["listings"] = {
                { ["item_id"] = 13463, ["item_name"] = "Dreamfoil", ["seller"] = "Thrall",
                  ["stack_size"] = 20, ["unit_buyout_price"] = 4500, ["time_left"] = 4 },
                { ["item_id"] = 0, ["stack_size"] = 1, ["unit_buyout_price"] = 1 },
            },
        },
        ["Nightslayer|Alliance"] = {
            ["scan_timestamp"] = 1795189999,
            ["faction"] = "Alliance",
            ["realm"] = "Nightslayer",
            ["region"] = "US",
            ["listings"] = {},
        },
    },
}
'''

V1 = '''
AHOracleDB = {
    ["scans"] = {
        ["Horde"] = {
            ["scan_timestamp"] = 1795000000,
            ["zone"] = "Orgrimmar",
            ["listings"] = {
                { ["item_id"] = 2447, ["stack_size"] = 5, ["unit_buyout_price"] = 50, ["duration_hours"] = 24 },
            },
        },
    },
}
'''


def _parse(tmp_path, text, **kw):
    p = tmp_path / "AHOracle.lua"
    p.write_text(text, encoding="utf-8")
    return list(parse.extract_scans(parse.parse_saved_variables(p), **kw))


def test_v2_realm_keyed_scans(tmp_path):
    scans = dict((s["realm"]["name"], s) for _, s in _parse(tmp_path, V2))
    hz = scans["Doomhowl"]
    assert hz["faction"] == "Horde" and hz["realm"] == {"region": "US", "name": "Doomhowl"}
    assert hz["client"] == {"interface": 11507, "season": 12, "hardcore": True,
                            "addon_version": "1.4.0"}
    # Invalid listing (item_id 0) is dropped; time_left is preserved.
    assert len(hz["listings"]) == 1 and hz["listings"][0]["time_left"] == 4
    assert scans["Nightslayer"]["faction"] == "Alliance"


def test_v1_needs_default_realm(tmp_path):
    assert _parse(tmp_path, V1) == []
    [(faction, scan)] = _parse(tmp_path, V1, default_realm={"region": "US", "name": "Doomhowl"})
    assert faction == "Horde" and scan["realm"]["name"] == "Doomhowl"
    # The v1 duration mapping was wrong, so it is not trusted.
    assert scan["listings"][0]["time_left"] == 0
