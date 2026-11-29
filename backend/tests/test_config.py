"""Where the watcher / CLI send data."""
from ahoracle.config import PUBLIC_API_URL, target


def test_target_precedence(monkeypatch):
    monkeypatch.delenv("AHORACLE_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # Nothing configured (e.g. the packaged watcher): upload to the public API.
    assert target({}) == ("api", PUBLIC_API_URL)
    assert target({"api_url": "https://example.test"}) == ("api", "https://example.test")
    assert target({"db_url": "sqlite:///x.db", "api_url": "https://example.test"}) == ("db", "sqlite:///x.db")
    assert target({"local": True})[0] == "db"
    # A database in the environment / backend/.env (developer setup) wins over the default.
    monkeypatch.setenv("AHORACLE_DB_URL", "sqlite:///dev.db")
    assert target({}) == ("db", "sqlite:///dev.db")
    assert target({"api_url": "https://example.test"}) == ("api", "https://example.test")
