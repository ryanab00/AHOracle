# Addon data sources

AHOracle reads the SavedVariables files that auction house addons already
write, so players can contribute data without switching addons. Every parser
lives in `backend/ahoracle/sources/` and implements one small interface.

## Supported addons

| Addon | File | What it records | Record type |
|---|---|---|---|
| AHOracle | `AHOracle.lua` | Every listing per full scan, plus listings seen while browsing | Full scan + price points |
| AuctionDB (AHDB) | `AuctionDB.lua` | Every listing per scan (no region) | Full scan |
| aux-addon | `aux-addon.lua` | Daily minimum buyout per item, ~11 days | Price points |
| Auctionator | `Auctionator.lua` | Daily low/high and max quantity per item (CBOR-encoded) | Price points |

`python cli.py sources` prints this list from the code.

**Not supported on purpose:** TradeSkillMaster's `AppHelper` data. It is
downloaded from TSM's own servers rather than observed by the player, and
republishing it would repackage another service's data.

## Two kinds of records

**Full scan**: every listing on one realm and faction AH at one moment. It
drives the live order book, vanished-listing detection (sold / relisted /
unknown), supply and the daily market value.

**Price points**: "the cheapest unit buyout seen for item X on day D", which
is what most AH addons keep. Price points fill in history for days without a
full scan and are never allowed to overwrite a day that has one. The chart
falls back to their min buyout, and the API marks those days with their
`Source`.

The exact dict shapes are documented at the top of
[`sources/base.py`](../backend/ahoracle/sources/base.py).

## Adding an addon

1. **Find the file and variables.** Look in
   `WTF/Account/<account>/SavedVariables/` for the addon's `.lua` file and note
   the top-level variable names (`NAME = {`).
2. **Read the addon's source, not just its output.** Field meanings (is a
   price per unit or per stack? which day does a timestamp belong to? which
   region?) are only reliable from the code that writes them. Cite the file
   in your module docstring, as `aux_addon.py` and `auctionator.py` do.
3. **Write the parser** in `backend/ahoracle/sources/<addon>.py`:

   ```python
   from .base import Context, Source, price_record, realm_dict, split_realm_faction

   class MyAddonSource(Source):
       name = "myaddon"                 # stored with every price point
       label = "My Addon"
       files = ("MyAddon.lua",)
       variables = ("MyAddonDB",)

       def parse(self, tables, ctx: Context):
           for key, data in (tables.get("MyAddonDB") or {}).items():
               realm, faction = split_realm_faction(key)      # "Realm Faction"
               observations = [
                   {"item_id": item_id, "day": epoch_seconds, "min_buyout": copper_per_unit}
                   for item_id, epoch_seconds, copper_per_unit in ...
               ]
               rec = price_record(self.name, realm_dict(realm, ctx), faction, observations)
               if rec:
                   yield rec
   ```

   `tables` holds the parsed variables. Strings keep their exact bytes:
   `s.encode("utf-8", "surrogateescape")` recovers binary data such as CBOR
   or LibSerialize output. Most addons don't record the region; use
   `realm_dict(name, ctx)`, which fills in the user's configured region.
4. **Register it** in `SOURCES` in `backend/ahoracle/sources/__init__.py`.
   The watcher, CLI and ingest API pick it up automatically.
5. **Add a test** in `backend/tests/test_sources.py` using a small
   *synthetic* fixture in the addon's real format. Never commit real
   SavedVariables: they contain character and account names.
6. **Check it against a real file locally**:

   ```bash
   cd backend
   python cli.py ingest --sv-file "path/to/SavedVariables/MyAddon.lua"
   python cli.py inspect
   ```

## Rules every parser follows

- **Prices are copper per unit.** Divide stack buyouts by stack size.
- **Skip what you can't map cleanly.** Random-suffix items ("of the Eagle"),
  battle pets and item-level variants share an item ID with different items,
  so parsers drop them rather than mix their prices in.
- **Days are UTC calendar days.** `price_record` aligns `day` for you; work
  out which calendar day the addon meant (see the aux note about prices
  belonging to the day *ending* at local midnight).
- **Never trust the file.** The ingest API re-validates everything, drops
  outlier prices against recent history, and rejects scans older than 7 days
  and price history older than 180 days.
