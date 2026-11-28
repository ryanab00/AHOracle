import os
import sys
import tempfile
from pathlib import Path

import pytest

# Point the app at a throwaway SQLite DB *before* anything imports ahoracle.api.
_TMP = Path(tempfile.mkdtemp()) / "test.db"
os.environ["AHORACLE_DB_URL"] = f"sqlite:///{_TMP.as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ahoracle.models import Base  # noqa: E402


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def make_scan(ts, listings, faction="Horde", realm="Doomhowl", region="US", **client):
    """listings: [(item_id, seller, stack, unit_price, time_left), ...]"""
    return {
        "realm": {"region": region, "name": realm},
        "client": {"interface": 11507, **client},
        "faction": faction,
        "zone": "Orgrimmar",
        "scan_timestamp": ts,
        "listings": [
            {"item_id": i, "item_name": f"Item {i}", "seller": s, "stack_size": q,
             "unit_buyout_price": p, "time_left": tl}
            for (i, s, q, p, tl) in listings
        ],
    }
