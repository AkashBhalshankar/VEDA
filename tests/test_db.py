# covers: F3, P1
"""SQLite database (F3)."""

import sqlite3
from contextlib import closing

import pytest

from veda import db


def test_init_creates_file_and_all_tables(tmp_path):
    path = tmp_path / "sub" / "veda.db"
    version = db.init_db(path)
    assert path.is_file()
    assert version == db.SCHEMA_VERSION
    assert set(db.TABLES) <= set(db.list_tables(path))


def test_init_is_idempotent_and_keeps_data(tmp_path):
    path = tmp_path / "veda.db"
    db.init_db(path)
    db.set_setting(path, "theme", "dark")
    assert db.init_db(path) == db.SCHEMA_VERSION
    assert db.get_setting(path, "theme") == "dark"


def test_settings_round_trip_and_overwrite(tmp_path):
    path = tmp_path / "veda.db"
    db.init_db(path)
    assert db.get_setting(path, "missing", "fallback") == "fallback"
    db.set_setting(path, "k", "1")
    db.set_setting(path, "k", "2")
    assert db.get_setting(path, "k") == "2"


def test_action_log_has_undo_column(tmp_path):
    path = tmp_path / "veda.db"
    db.init_db(path)
    with closing(db.connect(path)) as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(action_log)")}
    assert {"id", "ts", "tool", "args_json", "result_json", "undo_json", "status"} <= cols


def test_newer_schema_is_rejected(tmp_path):
    path = tmp_path / "veda.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        db.init_db(path)
