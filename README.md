# AH Oracle

[![CI](https://github.com/ryanab00/AHOracle/actions/workflows/ci.yml/badge.svg?branch=prod)](https://github.com/ryanab00/AHOracle/actions/workflows/ci.yml)

An open-source, community-driven auction house data platform for WoW Classic realms.
A desktop watcher reads the data that AH addons players already use (AHOracle, AuctionDB,
aux, Auctionator) and contributes it; a FastAPI service serves per-realm market data
to a Nuxt dashboard and to anyone who wants the API.

**Live:** [ahoracle.vercel.app](https://ahoracle.vercel.app) · API: [ahoracle-api.vercel.app](https://ahoracle-api.vercel.app/docs)

![Market overview: economy indices, movers and watchlist for one realm and faction](docs/screenshots/overview.png)

| Item detail: price history, units sold, order book | Professions: every recipe costed from live prices |
|---|---|
| ![Item page](docs/screenshots/item.png) | ![Professions page](docs/screenshots/professions.png) |

## 🏗️ Architecture

```
AHOracle / AuctionDB / aux / Auctionator
        → SavedVariables → watcher (sources/ parsers) ─┬─ local mode:  SQLite (backend/ahoracle.db)
                                                        └─ upload mode: POST /v1/ingest → hosted Postgres
                                                                              ↓
                                                          FastAPI read API  →  Nuxt dashboard
```

- **Addon:** player-initiated category scans plus passive fragment capture. Each scan records
  realm, region, faction, client version and the raw time-left code of every listing.
- **Addon parsers** (`backend/ahoracle/sources/`): one small class per AH addon, turning its
  SavedVariables into *full scans* (every listing) or *price points* (daily minimums).
  See [docs/SOURCES.md](docs/SOURCES.md) to add another addon.
- **Pipeline** (`backend/ahoracle/pipeline.py`): diffs each scan against the previous order book,
  classifies vanished listings (SOLD / RELISTED / UNKNOWN), drops outlier prices, and merges the scan
  into one daily bar per realm/faction/item. Runs on SQLite and PostgreSQL.
- **Ingest API:** `POST /v1/ingest` with a contributor key (`X-API-Key`), gzip bodies, schema
  validation, freshness checks and per-key rate limits.
- **Read API:** every endpoint takes `?region=US&realm=doomhowl`; `GET /realms` lists realms and
  data freshness. Interactive docs at `/docs`.

## 📋 Prerequisites

- Python 3.10+
- Node.js 18+
- WoW Classic with any supported AH addon: AHOracle (`Addon/AHOracle`), AuctionDB, aux or Auctionator

## 🚀 Setup & Installation

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
cd frontend && npm install
```

## 🏃‍♂️ How to Run (Development)

```bash
python start_dev.py               # watcher GUI + API (:8000) + Nuxt (:3000)
```

Backend commands (run from `backend/`):

| Command | What it does |
|---|---|
| `python cli.py ingest` | Import every supported addon's data found on this machine |
| `python cli.py ingest --sv-file PATH --region EU` | Import one file; region for addons that don't record it |
| `python cli.py sources` | List supported AH addons |
| `GET /v1/realms/{region}/{realm}/export` | Per-realm price table (what the addon's tooltips use) |
| `python cli.py inspect` | Rows per realm/faction |
| `python cli.py create-key --name someone` | Issue a contributor API key |
| `python cli.py realm doomhowl --flavor hardcore` | Correct a realm's game flavor |
| `python watcher.py` | Watch all addon files and import whenever WoW rewrites them |
| `python watcher.py --api-url URL --api-key KEY` | Same, but upload to a hosted API instead |
| `python -m pytest tests` | Run the test suite |

### Installing the addon
Download `AHOracle-<version>.zip` from the [releases](https://github.com/ryanab00/AHOracle/releases)
(also linked on the site's Upload page) and extract it into `World of Warcraft/<client>/Interface/AddOns/`.
Build the zip yourself with `python tools/build_addon.py` (version from the TOC); addon releases
are tagged `addon-vX.Y.Z`, watcher releases `watcher-vX.Y.Z`.

From a checkout, copy `Addon/AHOracle` into `World of Warcraft/<client>/Interface/AddOns/` (for example
`_classic_era_` or `_anniversary_`). Copy rather than symlink: the watcher overwrites
`AHOracle_Data.lua` in the installed copy, and a symlink would write real price data
into the repo.

### In game
- **Tooltip prices:** market value, min buyout, 7-day average and recent sales for
  your realm and faction (the AH you're standing at, otherwise your own). The watcher
  refreshes the data after every import; `/reload` to load it. `/aho tooltip` toggles.
- **`/aho price <item link or ID>`** prints the same numbers.
- **Scan suggestions:** opening an AH whose last full scan (by anyone) is older than
  24 hours prompts you to scan it.
- **Price API for other addons:** `AHOracle.API.GetPrice(itemID, "market" | "min" | "avg7" | "sold14")`
  returns copper per unit, or nil.

### How to Scan (In-Game)
1. Open the Auction House in a capital (or Gadgetzan / Booty Bay / Everlook for neutral).
2. Click **Scan** in the AHOracle window.
3. Log out or `/reload` so WoW writes SavedVariables; the watcher picks it up a few seconds later.

## 🗄️ Database Schema

| Table | Tier | Contents |
|---|---|---|
| `dim_realms` | dimension | region, realm, slug, flavor (era / hardcore / sod / anniversary / tbc) |
| `dim_items` | dimension | item names and metadata |
| `live_auction_book` | hot | current listings per realm+faction, replaced each full scan |
| `auction_event_log` | warm | vanished listings with classification, kept 14 days |
| `market_daily` | cold | one row per realm/faction/item/day: OHLC of market value, min buyout, median, supply, sold / unknown units; `source` is `scan` or the addon that supplied price points |
| `import_log` | bookkeeping | every price-point batch imported |
| `scan_log` | bookkeeping | every ingested scan, its contributor and client version |
| `contributors` | auth | hashed API keys and accept/reject counts |

**Market value** is TSM-style: the unit-weighted mean of the cheapest 15–30% of units on the AH.
**Sold** means a listing vanished before its time-left could have run out (it sold or was cancelled);
with daily scans most vanishes are **unknown** (sold or expired). A seller reposting the same stack at a
new price is **relisted**, not a sale.

## 📈 The terminal

The web UI is built like a market terminal:

- **Command bar** (`/` or Ctrl+K): type an item name, or a function code and Enter.
  `IDX HERBS` · `MOV` · `WL ADD black lotus` · `AH` · `ARB` · `HELP`.
- **Overview**: AH market cap, listings and units per faction; economy index cards;
  top movers; your watchlist.
- **Economy indices**: fixed baskets (raid consumables, herbs, ore & bars, cloth &
  leather, enchanting) priced at the day's lowest buyouts and **chain-linked** from 100,
  so items going in and out of stock don't move an index; only price changes do.
- **Movers**: each item's latest ask against its 30-day median, scored with a
  median-absolute-deviation z-score and limited to items with 3+ competing listings,
  so a single overpriced stack doesn't top the list.
- **Watchlists**: multiple named lists with ask, 1d/7d change and 30-day sparklines
  (saved in the browser for now).

## 🌍 Realms, game versions and recipes

- **Any realm, any Classic version.** Every scan records its realm, region and client, so
  data from Era, Anniversary/Hardcore and **WoW Forever** (patch 1.60, interface 16001) is kept
  apart. The realm picker groups realms by game version.
- **Connected realms.** Scans carry the realms that share that auction house
  (`GetAutoCompleteRealms`). Every realm in a cluster points at one market realm, so a scan from
  any of them lands in the same market (`dim_realms.market_realm_id`).
- **Recipes recorded in game.** Opening a profession window records its recipes (`Recipes.lua`).
  The watcher uploads them, and they're stored per game version (`captured_recipes`). They
  replace the bundled Classic recipe data where they differ, which is how new WoW Forever
  recipes get crafting costs without anyone maintaining a database. They're marked *recorded*
  on the site.
- **Passive collection.** Browsing the AH saves the prices you see between full scans.

### WoW Forever: live from the Blizzard API

Forever needs no scanning and nothing is stored for it. Blizzard publishes every Forever auction
house through its Game Data API (refreshed about hourly), so the API server fetches a market
when someone views it, keeps it in memory, and checks for a newer snapshot every 5 minutes
(`backend/ahoracle/live.py`). Each market is an in-memory SQLite database with the same tables
as the stored one, so every page, the crafting maths and the analyst work unchanged. Only
Classic Era (Whitemane, Doomhowl...), which has no API, is stored in Postgres.

- **Markets:** Forever has no realms. Each region runs one megaserver per ruleset, and each
  has its own Alliance, Horde and Blackwater (shown as Neutral) auction house. The realm picker
  lists them as e.g. "US · Forever PvP". The API lists all 15 houses under every ruleset, so the
  house-to-ruleset map in `live.HOUSES` comes from the community: 110/113/116 PvP,
  111/114/117 Normal, 112/115/118 Hardcore (empty until it opens), 119-121 RP, 123-125 RP-PvP.
- **What you get:** live order books, prices, supply, crafting costs, arbitrage, and sales
  counted between snapshots by auction ID. There's no long-term history, since Blizzard only
  serves the current snapshot.
- **Cost:** a busy market is about 1.8M listings and loads in about 5 s on first view. Responses
  carry `s-maxage=300`, so the CDN answers repeat requests.
- **Item names:** a daily GitHub Action (`.github/workflows/forever.yml`) looks up names for
  Forever items that `dim_items` doesn't know yet. That's the only Forever-related thing written
  to the database.
- **Addon scans from Forever** are accepted but not stored.

To turn it on:

1. Create a client at [develop.battle.net](https://develop.battle.net/access/clients). The
   same client can handle Battle.net sign-in.
2. Set `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` on the Vercel API project. Without
   them, Forever markets just don't appear.
3. For item names, add repo secrets `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET` and
   `AHORACLE_DB_URL`.

`python cli.py forever --region us` lists the rulesets and houses as the API reports them.

## 📤 Contributing data

- **Website:** the [Upload page](https://ahoracle.vercel.app/upload) takes a SavedVariables file
  (AHOracle, AuctionDB, aux or Auctionator) by drag and drop, compresses it in the browser and
  sends it to `POST /v1/upload`. Files over ~4.4 MB compressed (a large
  AuctionDB history) need the watcher.
- **Watcher (`AHOracleWatcher.exe`, [download](https://github.com/ryanab00/AHOracle/releases/latest)):** uploads automatically to `POST /v1/ingest` whenever the
  game writes its files, and refreshes the addon's tooltip prices. It runs in the system tray
  (closing the window keeps it running), can start with Windows hidden (per-user Run key,
  `--minimized`), and only one copy runs at a time. Build it with `python tools/build_watcher.py`
  (needs `requirements-dev.txt`); `AHOracleWatcher.exe --selftest report.txt` checks a build
  without uploading. Without a `db_url`/`api_url` it sends to the public API; a developer
  `backend/.env` database is used only when running from source.
- **Accounts: sign in with Discord or Battle.net.** Signing in on the Upload page gives the
  browser an upload key (`X-API-Key`); **Create watcher key** makes one to paste into the
  watcher (**Upload key...**). Every upload is credited to an account with per-account limits,
  and `python cli.py --db "$AHORACLE_DB_URL" ban <id>` blocks one and revokes its keys (a ban
  survives signing in again; `contributors` lists accounts). The flow is stateless: an
  HMAC-signed `state` plus a browser nonce, and the key comes back in the URL fragment.
- **Keyless uploads** count as `anonymous`, limited per IP (`AHORACLE_UPLOADS_PER_IP_PER_HOUR`,
  default 12). They're allowed only until a sign-in provider is configured, unless
  `AHORACLE_KEYLESS_UPLOADS=on|off` says otherwise. Outlier filtering applies either way.

### Turning on sign-in
1. Create an app: [Discord](https://discord.com/developers/applications) (OAuth2 → Redirects) and/or
   [Battle.net](https://develop.battle.net/access/clients). Add the redirect URL
   `https://<api host>/v1/auth/discord/callback` (or `/battlenet/callback`).
2. Set `DISCORD_CLIENT_ID` + `DISCORD_CLIENT_SECRET` (and/or `BATTLENET_CLIENT_ID` +
   `BATTLENET_CLIENT_SECRET`) on the API server. Optional: `AHORACLE_AUTH_SECRET` (state signing;
   derived from the client secrets otherwise), `AHORACLE_SITE_URL`, `AHORACLE_PUBLIC_API`.
3. Redeploy. The Upload page shows the sign-in buttons by itself (`GET /v1/auth/config`).

## 🤖 The analyst (Claude)

`ASK <question>` in the command bar, or the **Analyst** page, answers questions like
*"Should I craft or buy 5 Greater Fire Protection Potions?"* or *"Which raid consumables are
cheaper on Alliance?"* using live realm data.

- **How it works:** `POST /v1/analyst` runs a tool-use loop with Claude Haiku (`claude-haiku-5-5`, set
  `AHORACLE_ANALYST_MODEL` for a bigger model)
  via the Anthropic SDK's Tool Runner (`backend/ahoracle/analyst/`). The model has nine
  read-only tools over the same analytics the terminal uses: item search, quotes, price
  history, exact cost to buy N units from the order book, cross-faction comparison, movers,
  indices, recursive craft-vs-buy costing, and market freshness. The UI shows which tools
  each answer used.
- **Grounding:** the system prompt requires every number to come from a tool result, and
  flags stale data and thin markets. Tool errors go back to the model as errors rather
  than crashing the request.
- **Cost controls:** prompt caching across loop turns, a 10-turn cap per question, per-IP
  and daily rate limits, and `AHORACLE_ANALYST=off`.
- **Tests:** `tests/test_analyst.py` drives the real SDK loop against a scripted fake API
  (parallel tool calls, tool errors, refusals, running out of turns). No network needed.
- **Eval:** `python tools/eval_analyst.py --realm doomhowl --yes` asks real questions and
  grades the answers against ground truth computed from the database (gold amounts within
  3%, the right verdict or faction, the right tools, no invented prices). It calls the paid
  API, so it only runs with `--yes`, and it prints token usage and estimated cost.

Set `ANTHROPIC_API_KEY` on the API server (or `ant auth login`) to enable it.

## 🧪 Modules

- **Market Dashboard:** Browse unique items with min/max prices and total supply.
- **Item Detail:** Chart price/volume over time, view cumulative order book depth, and see current listings.
- **Consumables Tracker:** Calculates the exact cost to craft raid consumables based on current AH reagent prices (Order Book matching).

## 🛠️ Configuration
Copy `backend/.env.example` to `backend/.env`. With no database URL set, everything uses the local
SQLite file `backend/ahoracle.db`. Watcher settings live in `~/.ahoracle/config.json`.

---

## 🌐 Deployment (Vercel + any Postgres)

The site is two Vercel projects pointing at the same GitHub repo:

| Project | Root Directory | Environment variables |
|---|---|---|
| API (FastAPI) | `backend` | `DATABASE_URL` = a Postgres connection string (Supabase, Render, etc.) |
| Web (Nuxt) | `frontend` | `NUXT_PUBLIC_API_BASE` = the API project's URL |

`backend/index.py` exposes the FastAPI app for Vercel; Nuxt is detected automatically.
Live at ahoracle.vercel.app and ahoracle-api.vercel.app (API project uses Vercel's FastAPI preset).
Pushing to `prod` redeploys both. To move existing data into the hosted DB, run
`python tools/copy_db.py` (local `ahoracle.db` → `AHORACLE_DB_URL`). New scans go there directly once
`AHORACLE_DB_URL` is set in `backend/.env`.

### Branches and environments

| Branch | Deploys to | Database |
|---|---|---|
| `prod` | production: ahoracle.vercel.app, ahoracle-api.vercel.app | Neon `production` branch |
| `test` | Vercel preview deployments (behind Vercel login) | Neon `test` branch, a copy-on-write fork of production |

Work on `test` (or a feature branch with a pull request), let CI pass, then merge into `prod`.
Preview sites call the production API (`NUXT_PUBLIC_API_BASE`), so frontend changes can be checked
against real data; the preview API has its own `DATABASE_URL` scoped to the `test` branch, so
uploads and schema changes there never touch production. Reset the test data with
`neonctl branches reset test --parent`.

---

## 🗺️ Planned Features (Roadmap)

We are moving away from relying on AHDB and building a fully integrated AHOracle ecosystem.

### 1. The AHOracle Addon (Replacing AHDB & TSM)
- **Standalone Scanning:** Remove the dependency on AHDB (which forces annoying tooltips on users). AHOracle will natively use `C_AuctionHouse` for clean, fast scanning.
- **TSM Replacement:** Feature comprehensive accounting, shopping lists, and custom tooltips that pull directly from our up-to-date, community-driven database (rather than TSM's hours-late app data).
- **Fragmented Scanning:** Passively collect data as users browse the AH, filling gaps between full scans.
- **Smart Prompts:** If a user is browsing a category with stale data, the addon will prompt them to run a full scan to share with the network.
- **Tooltips:** Feature purchase disction from ally and horde

### 2. Dual Scan Modes
- **Fast Scan:** A quick, names-less snapshot of the entire AH for immediate price updates.
- **Long Scan:** Captures seller names and listing durations. This enables advanced analytics to pinpoint:
  - Frequent AH "dumpers" and undercutters.
  - Big market players and whales.
  - Cancel/relist behaviors.

### 3. AHOracle Desktop Client (EXE)
- A lightweight background executable for users to install alongside the game.
- Automatically uploads SavedVariables data to the central API the moment a user logs out, ensuring the community database is *always* up-to-the-minute (unlike TSM).
- Zero-configuration setup for non-technical users.
- Asks for where the wow installtion is, then finds the SavedVar file from there, needs a unique footprint to prevent false data uploads.

### 4. Advanced Market Intelligence
- **Crafting & Arbitrage:** Factor in auction house cut, vendor mats, and cross-faction arbitrage.
- **Bounty Board / Procurement:** A web interface to request bulk materials and have players fulfill them.
- **Chat bot**: Helps you to optimize trade patterns, example, you want to get more gold on Ally, it'll tell you certain farms for highly sought after items (troll necklaces), or items that cost more on Ally rather than horde.

### 5. Web page features
- **Big ticket item pages**
- **Raid consumes page**