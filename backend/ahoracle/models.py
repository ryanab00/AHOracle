"""SQLAlchemy models for the AHOracle warehouse.

Every fact table is keyed by (realm_id, faction, ...). `realm_id` points at
`dim_realms`, so region / realm name / game flavor are stored once per realm
instead of on millions of rows.

Storage tiers:
  hot   live_auction_book   current order book per realm+faction (replaced each full scan)
  warm  auction_event_log   vanished listings, raw, kept RAW_EVENT_RETENTION_DAYS
  cold  market_daily        one row per realm/faction/item/day, kept forever
"""
from sqlalchemy import (
    BigInteger, Boolean, Float, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# Auto-incrementing PK that's BIGINT on Postgres, INTEGER on SQLite.
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


# ─── Dimensions ──────────────────────────────────────────────────────────

class DimRealm(Base):
    """One row per realm. `flavor` is derived from client info at ingest
    (era / hardcore / sod / anniversary / ...) and can be corrected here."""
    __tablename__ = "dim_realms"

    realm_id:   Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region:     Mapped[str] = mapped_column(String(4))        # US, EU, KR, TW, CN
    name:       Mapped[str] = mapped_column(String(64))       # as returned by GetRealmName()
    slug:       Mapped[str] = mapped_column(String(64))       # url-safe lowercase name
    flavor:     Mapped[str] = mapped_column(String(20))
    first_seen: Mapped[int] = mapped_column(BigInteger)
    # Connected realms share one auction house. Every realm in a cluster points
    # at one "market" realm that holds the cluster's data; NULL = its own market.
    market_realm_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("region", "slug", name="uq_realm_region_slug"),
    )


class DimItem(Base):
    __tablename__ = "dim_items"

    item_id:        Mapped[int] = mapped_column(Integer, primary_key=True)
    item_name:      Mapped[str] = mapped_column(String(100), nullable=True)
    max_stack_size: Mapped[int] = mapped_column(Integer, nullable=True)
    quality:        Mapped[str] = mapped_column(String(20), nullable=True)
    # Recorded by the addon during scans (GetItemInfoInstant / GetAuctionItemInfo);
    # the AH view filters on them.
    item_class:     Mapped[str] = mapped_column(String(40), nullable=True)    # "Consumable", "Armor"...
    item_subclass:  Mapped[str] = mapped_column(String(40), nullable=True)    # "Potion", "Cloth"...
    required_level: Mapped[int] = mapped_column(Integer, nullable=True)
    equip_slot:     Mapped[str] = mapped_column(String(32), nullable=True)    # "INVTYPE_HEAD"...


# ─── Contributors (crowdsourced ingest) ──────────────────────────────────

class Contributor(Base):
    __tablename__ = "contributors"

    contributor_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name:           Mapped[str] = mapped_column(String(64))
    api_key_hash:   Mapped[str] = mapped_column(String(64), unique=True, index=True)  # sha256 hex
    created_at:     Mapped[int] = mapped_column(BigInteger)
    is_active:      Mapped[bool] = mapped_column(Boolean, default=True)
    scans_accepted: Mapped[int] = mapped_column(Integer, default=0)
    scans_rejected: Mapped[int] = mapped_column(Integer, default=0)
    listings_dropped: Mapped[int] = mapped_column(Integer, default=0)  # failed outlier checks
    # Set for accounts created by signing in ("discord" / "battlenet" + that
    # service's user id); NULL for CLI-created keys and the anonymous bucket.
    auth_provider:  Mapped[str | None] = mapped_column(String(16), nullable=True)
    external_id:    Mapped[str | None] = mapped_column(String(64), nullable=True)


class ContributorKey(Base):
    """Upload keys for signed-in contributors: one per browser sign-in, plus any
    the user creates for the watcher. Stored as SHA-256 hashes."""
    __tablename__ = "contributor_keys"

    key_hash:       Mapped[str] = mapped_column(String(64), primary_key=True)
    contributor_id: Mapped[int] = mapped_column(Integer, index=True)
    label:          Mapped[str] = mapped_column(String(32))     # "web" or "watcher"
    created_at:     Mapped[int] = mapped_column(BigInteger)


# ─── Hot storage ─────────────────────────────────────────────────────────

class LiveAuctionBook(Base):
    __tablename__ = "live_auction_book"

    id:                Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    realm_id:          Mapped[int] = mapped_column(Integer)
    faction:           Mapped[str] = mapped_column(String(10))
    scan_timestamp:    Mapped[int] = mapped_column(BigInteger)
    item_id:           Mapped[int] = mapped_column(Integer)
    item_name:         Mapped[str] = mapped_column(String(100), nullable=True)
    seller:            Mapped[str] = mapped_column(String(50), nullable=True)
    stack_size:        Mapped[int] = mapped_column(Integer)
    unit_buyout_price: Mapped[int] = mapped_column(BigInteger)
    # Raw GetAuctionItemTimeLeft code: 1 <30m, 2 30m-2h, 3 2h-12h, 4 >12h (0 unknown)
    time_left:         Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        Index("idx_lab_realm_faction_item", "realm_id", "faction", "item_id"),
    )


# ─── Warm storage: vanished listings ─────────────────────────────────────

class AuctionEventLog(Base):
    """A listing present in the previous full scan but absent from this one.

    disappearance_type:
      SOLD      vanished before its time-left could have run out (sold or cancelled)
      EXPIRED   reserved for the future sold/expired classifier
      RELISTED  same seller re-posted the same item+stack at a new price
      UNKNOWN   gap between scans too long to tell (common with daily scans)
    """
    __tablename__ = "auction_event_log"

    event_id:           Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    realm_id:           Mapped[int] = mapped_column(Integer)
    faction:            Mapped[str] = mapped_column(String(10))
    item_id:            Mapped[int] = mapped_column(Integer)
    seller:             Mapped[str] = mapped_column(String(50), nullable=True)
    unit_price:         Mapped[int] = mapped_column(BigInteger)
    quantity:           Mapped[int] = mapped_column(Integer)
    time_left:          Mapped[int] = mapped_column(Integer, default=0)
    last_seen:          Mapped[int] = mapped_column(BigInteger)
    detected_at:        Mapped[int] = mapped_column(BigInteger)
    disappearance_type: Mapped[str] = mapped_column(String(10))

    __table_args__ = (
        Index("idx_ael_realm_faction_item_ts", "realm_id", "faction", "item_id", "detected_at"),
        Index("idx_ael_detected", "detected_at"),
    )


# ─── Cold storage: daily bars ────────────────────────────────────────────

class MarketDaily(Base):
    """One bar per realm/faction/item/UTC day, merged incrementally per scan.

    Price fields are per-unit copper.
      open/high/low/close  of market_value across the day's scans
      market_value         mean of per-scan market values (see pipeline.market_value)
      min_buyout           lowest unit buyout seen that day
      median_price         unit-weighted median of the latest scan
      supply               units listed in the latest scan
      sold_units/value     vanishes classified SOLD that day (value -> VWAP)
      unknown_units        vanishes that may have sold or expired
    Price fields are NULL on days an item had sales but no listings left.
    """
    __tablename__ = "market_daily"

    day:          Mapped[int] = mapped_column(BigInteger, primary_key=True)   # epoch of 00:00 UTC
    realm_id:     Mapped[int] = mapped_column(Integer, primary_key=True)
    faction:      Mapped[str] = mapped_column(String(10), primary_key=True)
    item_id:      Mapped[int] = mapped_column(Integer, primary_key=True)

    open_price:   Mapped[int] = mapped_column(BigInteger, nullable=True)
    high_price:   Mapped[int] = mapped_column(BigInteger, nullable=True)
    low_price:    Mapped[int] = mapped_column(BigInteger, nullable=True)
    close_price:  Mapped[int] = mapped_column(BigInteger, nullable=True)
    market_value: Mapped[int] = mapped_column(BigInteger, nullable=True)
    min_buyout:   Mapped[int] = mapped_column(BigInteger, nullable=True)
    median_price: Mapped[int] = mapped_column(BigInteger, nullable=True)
    supply:       Mapped[int] = mapped_column(Integer, default=0)
    listings:     Mapped[int] = mapped_column(Integer, default=0)
    scan_count:   Mapped[int] = mapped_column(Integer, default=1)
    sold_units:   Mapped[int] = mapped_column(Integer, default=0)
    sold_value:   Mapped[int] = mapped_column(BigInteger, default=0)  # sum(price*qty), for VWAP
    unknown_units: Mapped[int] = mapped_column(Integer, default=0)    # vanished, sold-or-expired
    # "scan" when built from full scans; otherwise the price-point source
    # ("aux", "auctionator", ...), which only supplies min_buyout/supply.
    source:       Mapped[str] = mapped_column(String(24), default="scan")

    __table_args__ = (
        Index("idx_md_realm_faction_day", "realm_id", "faction", "day"),
        Index("idx_md_item", "item_id", "realm_id", "faction"),
    )


# ─── Book-keeping ────────────────────────────────────────────────────────

class ScanLog(Base):
    __tablename__ = "scan_log"

    realm_id:        Mapped[int] = mapped_column(Integer, primary_key=True)
    faction:         Mapped[str] = mapped_column(String(10), primary_key=True)
    scan_timestamp:  Mapped[int] = mapped_column(BigInteger, primary_key=True)
    zone:            Mapped[str] = mapped_column(String(80), nullable=True)
    listing_count:   Mapped[int] = mapped_column(Integer)
    dropped_count:   Mapped[int] = mapped_column(Integer, default=0)
    vanished_count:  Mapped[int] = mapped_column(Integer, default=0)
    ingested_at:     Mapped[int] = mapped_column(BigInteger)
    contributor_id:  Mapped[int] = mapped_column(Integer, nullable=True)  # null = local ingest
    client_interface: Mapped[int] = mapped_column(Integer, nullable=True)
    client_season:   Mapped[int] = mapped_column(Integer, nullable=True)
    addon_version:   Mapped[str] = mapped_column(String(20), nullable=True)

    __table_args__ = (
        Index("idx_scanlog_contrib_ingested", "contributor_id", "ingested_at"),
    )


class ImportLog(Base):
    """One row per batch of price points (from aux, Auctionator, fragments...)."""
    __tablename__ = "import_log"

    import_id:      Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    realm_id:       Mapped[int] = mapped_column(Integer)
    faction:        Mapped[str] = mapped_column(String(10))
    source:         Mapped[str] = mapped_column(String(24))
    observations:   Mapped[int] = mapped_column(Integer)
    rows_written:   Mapped[int] = mapped_column(Integer)
    first_day:      Mapped[int] = mapped_column(BigInteger, nullable=True)
    last_day:       Mapped[int] = mapped_column(BigInteger, nullable=True)
    imported_at:    Mapped[int] = mapped_column(BigInteger)
    contributor_id: Mapped[int] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        Index("idx_import_contrib_ts", "contributor_id", "imported_at"),
    )


# Faction values accepted everywhere.
FACTIONS = ("Alliance", "Horde", "Neutral")

__all__ = [
    "Base", "DimRealm", "DimItem", "Contributor", "LiveAuctionBook",
    "AuctionEventLog", "MarketDaily", "ScanLog", "ImportLog", "FACTIONS",
]


class CapturedRecipe(Base):
    """Recipes recorded by the addon from players' profession windows.

    Kept per game flavor, since new game versions (WoW Forever) add and change
    recipes. `recipe_key` is "<profession>:<recipe name>" as the client shows it.
    """
    __tablename__ = "captured_recipes"

    flavor:         Mapped[str] = mapped_column(String(20), primary_key=True)
    recipe_key:     Mapped[str] = mapped_column(String(160), primary_key=True)
    name:           Mapped[str] = mapped_column(String(120))
    profession:     Mapped[str] = mapped_column(String(40))
    spell_id:       Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    made_min:       Mapped[int] = mapped_column(Integer, default=1)
    made_max:       Mapped[int] = mapped_column(Integer, default=1)
    reagents:       Mapped[str] = mapped_column(Text)        # JSON {"item_id": count}
    interface:      Mapped[int] = mapped_column(Integer, default=0)
    first_seen:     Mapped[int] = mapped_column(BigInteger)
    last_seen:      Mapped[int] = mapped_column(BigInteger)
