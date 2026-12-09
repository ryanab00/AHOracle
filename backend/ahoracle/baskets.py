"""Economy indices: fixed baskets of items, priced daily.

Each basket is {item_id: (name, quantity)}. An index's value on a day is the
cost of buying the whole basket at that day's lowest buyout (forward-filled up
to INDEX_FILL_DAYS when an item wasn't seen). Names are documentation; every ID
was checked against item names from real scans when the basket was written.
"""

INDICES: dict[str, dict] = {
    "raid": {
        "label": "Raid Consumables",
        "description": "One raider's consumables for a night: flask, potions, elixirs, food, weapon buffs.",
        "items": {
            13510: ("Flask of the Titans", 1),
            13446: ("Major Healing Potion", 4),
            13444: ("Major Mana Potion", 4),
            13452: ("Elixir of the Mongoose", 2),
            13454: ("Greater Arcane Elixir", 2),
            9206: ("Elixir of Giants", 2),
            13457: ("Greater Fire Protection Potion", 2),
            5634: ("Free Action Potion", 1),
            13442: ("Mighty Rage Potion", 2),
            20452: ("Smoked Desert Dumplings", 4),
            18262: ("Elemental Sharpening Stone", 2),
            20749: ("Brilliant Wizard Oil", 1),
        },
    },
    "herbs": {
        "label": "Herbs",
        "description": "High-level herbs used in raid alchemy.",
        "items": {
            13463: ("Dreamfoil", 20),
            13464: ("Golden Sansam", 20),
            13465: ("Mountain Silversage", 20),
            13466: ("Plaguebloom", 20),
            13467: ("Icecap", 10),
            8846: ("Gromsblood", 20),
            8831: ("Purple Lotus", 20),
            13468: ("Black Lotus", 1),
        },
    },
    "metals": {
        "label": "Ore & Bars",
        "description": "Endgame mining output.",
        "items": {
            10620: ("Thorium Ore", 20),
            12359: ("Thorium Bar", 20),
            3858: ("Mithril Ore", 20),
            3860: ("Mithril Bar", 20),
            7911: ("Truesilver Ore", 10),
            12360: ("Arcanite Bar", 1),
            11370: ("Dark Iron Ore", 10),
        },
    },
    "cloth": {
        "label": "Cloth & Leather",
        "description": "Endgame cloth and leather.",
        "items": {
            14047: ("Runecloth", 20),
            4338: ("Mageweave Cloth", 20),
            14256: ("Felcloth", 5),
            8170: ("Rugged Leather", 20),
            4304: ("Thick Leather", 20),
        },
    },
    "enchanting": {
        "label": "Enchanting Mats",
        "description": "Endgame enchanting reagents.",
        "items": {
            16204: ("Illusion Dust", 20),
            16203: ("Greater Eternal Essence", 5),
            14344: ("Large Brilliant Shard", 5),
            11176: ("Dream Dust", 20),
            11178: ("Large Radiant Shard", 5),
        },
    },
    "dmf": {
        "label": "Darkmoon Faire Turn-ins",
        "description": "One of each ticket turn-in: drops and crafted items that sell to Faire-goers.",
        "items": {
            5134: ("Small Furry Paw", 1),
            11407: ("Torn Bear Pelt", 1),
            4582: ("Soft Bushy Tail", 1),
            5117: ("Vibrant Plume", 1),
            11404: ("Evil Bat Eye", 1),
            19933: ("Glowing Scorpid Blood", 1),
            4363: ("Copper Modulator", 1),
            4375: ("Whirring Bronze Gizmo", 1),
            9313: ("Green Firework", 1),
            11590: ("Mechanical Repair Kit", 1),
            15994: ("Thorium Widget", 1),
            2309: ("Embossed Leather Boots", 1),
            2314: ("Toughened Leather Armor", 1),
            8185: ("Turtle Scale Leggings", 1),
            15564: ("Rugged Armor Kit", 1),
        },
    },
}

INDEX_FILL_DAYS = 7      # carry a price forward this many days when unseen
INDEX_MIN_COVERAGE = 0.7  # skip days where less of the basket than this is priced
