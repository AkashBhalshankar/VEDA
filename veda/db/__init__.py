"""SQLite access: connect, create/migrate the schema, simple settings helpers."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from veda.db.schema import MIGRATIONS, SCHEMA_VERSION, TABLES

__all__ = ["connect", "init_db", "get_setting", "set_setting", "list_tables", "SCHEMA_VERSION", "TABLES"]


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a connection with row access by column name and foreign keys on."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path: str | Path) -> int:
    """Create the database file if needed and apply pending migrations. Returns the schema version."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as conn:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        if current > SCHEMA_VERSION:
            raise RuntimeError(f"Database version {current} is newer than this VEDA supports ({SCHEMA_VERSION})")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            conn.executescript(MIGRATIONS[version])
            conn.execute(f"PRAGMA user_version = {int(version)}")
            conn.commit()
        return conn.execute("PRAGMA user_version").fetchone()[0]


def list_tables(path: str | Path) -> list[str]:
    """Return user table names in the database, sorted."""
    with closing(connect(path)) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        return [row["name"] for row in rows]


def get_setting(path: str | Path, key: str, default: str | None = None) -> str | None:
    """Read one value from the settings table."""
    with closing(connect(path)) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(path: str | Path, key: str, value: str) -> None:
    """Insert or replace one value in the settings table."""
    with closing(connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
