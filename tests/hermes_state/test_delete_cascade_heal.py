"""A database created before a table gained ``ON DELETE CASCADE`` is repaired on open.

Regression for HER-20: extraction records blocked every session delete.
"""

import logging
import sqlite3
from contextlib import closing

from hermes_state import SessionDB

_TABLE = "compaction_memory_extractions"
_OLD_DDL = f"""CREATE TABLE {_TABLE} (
    compaction_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    status TEXT NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{{}}',
    updated_at REAL NOT NULL__EXTRA__
)"""


def _legacy_db(path, extra_column=""):
    """A real database whose extraction table has the old shape and some rows."""
    db = SessionDB(path)
    db.create_session("doomed", "cli")
    db.create_session("kept", "cli")
    db.close()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"DROP TABLE {_TABLE}")
        conn.execute(_OLD_DDL.replace("__EXTRA__", extra_column))
        conn.executemany(
            f"INSERT INTO {_TABLE} (compaction_id, session_id, status, result_json, updated_at) "
            "VALUES (?, ?, 'completed', '{\"n\": 1}', 1.5)",
            [("a", "doomed"), ("b", "kept"), ("orphan", "gone")],
        )
        conn.commit()


def _rows(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(f"SELECT * FROM {_TABLE} ORDER BY compaction_id").fetchall()


def test_old_table_is_rebuilt_so_deleting_a_session_removes_only_its_records(tmp_path, caplog):
    path = tmp_path / "state.db"
    _legacy_db(path)
    before = {row[0]: row for row in _rows(path)}

    with caplog.at_level(logging.WARNING, logger="hermes_state"):
        db = SessionDB(path)
    try:
        assert _rows(path) == [before["a"], before["b"]]
        assert any("1 row" in record.getMessage() for record in caplog.records)
        assert db.delete_session("doomed")
    finally:
        db.close()
    assert _rows(path) == [before["b"]]


def test_failed_rebuild_keeps_the_old_table_and_still_opens(tmp_path):
    path = tmp_path / "state.db"
    # A column this code does not declare cannot be copied, so the rebuild must refuse.
    _legacy_db(path, extra_column=", from_a_newer_build TEXT")
    before = _rows(path)

    db = SessionDB(path)
    try:
        assert db.get_session("kept")
    finally:
        db.close()
    assert _rows(path) == before


def test_a_table_whose_orphans_are_not_disposable_keeps_every_row(tmp_path, caplog):
    """Usage and cost rows survive even without a parent session (lost-and-found stubs one for them)."""
    path = tmp_path / "state.db"
    db = SessionDB(path)
    db.create_session("kept", "cli")
    db.close()
    with closing(sqlite3.connect(path)) as conn:
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'session_model_usage'").fetchone()[0]
        conn.execute("DROP TABLE session_model_usage")
        conn.execute(ddl.replace(" ON DELETE CASCADE", ""))
        conn.executemany(
            "INSERT INTO session_model_usage (session_id, model, estimated_cost_usd) VALUES (?, 'm', 2.5)",
            [("kept",), ("gone",)])
        conn.commit()
        old_shape = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'session_model_usage'").fetchone()
        before = conn.execute("SELECT * FROM session_model_usage ORDER BY session_id").fetchall()

    with caplog.at_level(logging.WARNING, logger="hermes_state"):
        SessionDB(path).close()

    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT * FROM session_model_usage ORDER BY session_id").fetchall() == before
        assert conn.execute("SELECT sql FROM sqlite_master WHERE name = 'session_model_usage'").fetchone() == old_shape
    assert any("session_model_usage" in record.getMessage() for record in caplog.records)
