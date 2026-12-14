"""Repair tables created before ``SCHEMA_SQL`` gave one of their foreign keys ``ON DELETE CASCADE``.

``CREATE TABLE IF NOT EXISTS`` never changes an existing table and SQLite cannot ALTER a
constraint, so such a table has to be rebuilt. Which tables need it is derived from
``SCHEMA_SQL``; there is no per-table list here.

Never import hermes_state (cycle).
"""

import contextlib
import logging
import random
import sqlite3
import time
from typing import Dict, List, Tuple

from hermes_state_common import SCHEMA_SQL
from hermes_state_errors import is_sqlite_lock_error

logger = logging.getLogger("hermes_state")

_REBUILD_SUFFIX = "__cascade_rebuild"
_RETRY_JITTER_S = (0.05, 0.25)
# The only tables whose rows without a parent may be left out of a rebuild (extraction records are not
# memories). Every other table keeps all its rows: one with orphans is not rebuilt.
_DISPOSABLE_ORPHANS = frozenset({"compaction_memory_extractions"})

# One foreign key: (parent table, ((child column, parent column), ...), delete action)
ForeignKey = Tuple[str, Tuple[Tuple[str, str], ...], str]


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _foreign_keys(cursor, table: str) -> List[ForeignKey]:
    keys: Dict[int, Tuple[str, List[Tuple[str, str]], str]] = {}
    # row: (id, seq, parent, from, to, on_update, on_delete, match)
    for row in cursor.execute(f"PRAGMA foreign_key_list({_quote(table)})").fetchall():
        keys.setdefault(row[0], (row[2], [], row[6]))[1].append((row[3], row[4]))
    return [(parent, tuple(columns), action) for parent, columns, action in keys.values()]


def _columns(cursor, table: str) -> List[str]:
    return [row[1] for row in cursor.execute(f"PRAGMA table_info({_quote(table)})").fetchall()]


def _tables_missing_a_cascade(cursor) -> List[Tuple[str, str, List[ForeignKey]]]:
    """``(table, declared CREATE statement, declared foreign keys)`` for each stale table."""
    with contextlib.closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(SCHEMA_SQL)
        ref = reference.cursor()
        declared = ref.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND sql LIKE '%ON DELETE CASCADE%'"
        ).fetchall()
        stale = []
        for table, ddl in declared:
            keys = _foreign_keys(ref, table)
            cascades = {key for key in keys if key[2] == "CASCADE"}
            if _columns(cursor, table) and not cascades <= set(_foreign_keys(cursor, table)):
                stale.append((table, ddl, keys))
        return stale


def _rebuild(cursor, table: str, ddl: str, keys: List[ForeignKey]) -> int:
    """Replace *table* inside the caller's transaction; returns the orphan rows left out, and
    raises when there are any in a table not in ``_DISPOSABLE_ORPHANS``.

    Builds the replacement beside the original and renames it into place: renaming the
    original away would make SQLite repoint other tables' references at the old copy.
    """
    replacement = table + _REBUILD_SUFFIX
    cursor.execute(ddl.replace(table, replacement, 1))
    columns = _columns(cursor, table)
    undeclared = set(columns) - set(_columns(cursor, replacement))
    if undeclared:
        raise RuntimeError(f"columns this version does not declare would be lost: {sorted(undeclared)}")

    has_parent = []
    for parent, pairs, _action in keys:
        unset = " OR ".join(f"o.{_quote(child)} IS NULL" for child, _ in pairs)
        match = " AND ".join(f"p.{_quote(to)} = o.{_quote(child)}" for child, to in pairs)
        has_parent.append(f"({unset} OR EXISTS (SELECT 1 FROM {_quote(parent)} p WHERE {match}))")
    names = ", ".join(_quote(column) for column in columns)
    kept = f"SELECT {names} FROM {_quote(table)} o WHERE {' AND '.join(has_parent) or '1'}"
    attached = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name = ? AND type IN ('index', 'trigger') AND sql IS NOT NULL",
        (table,),
    ).fetchall()

    cursor.execute(f"INSERT INTO {_quote(replacement)} ({names}) {kept}")
    expected = cursor.execute(f"SELECT COUNT(*) FROM ({kept})").fetchone()[0]
    copied = cursor.execute(f"SELECT COUNT(*) FROM {_quote(replacement)}").fetchone()[0]
    changed = cursor.execute(f"{kept} EXCEPT SELECT {names} FROM {_quote(replacement)} LIMIT 1").fetchone()
    if copied != expected or changed is not None:
        raise RuntimeError("copied rows do not match the originals")

    orphans = cursor.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0] - expected
    if orphans and table not in _DISPOSABLE_ORPHANS:
        raise RuntimeError(f"{orphans} row(s) have no parent and must not be discarded")
    cursor.execute(f"DROP TABLE {_quote(table)}")
    cursor.execute(f"ALTER TABLE {_quote(replacement)} RENAME TO {_quote(table)}")
    for (sql,) in attached:
        cursor.execute(sql)
    return orphans


def _rebuild_in_transaction(cursor, table: str, ddl: str, keys: List[ForeignKey], patience_s: float) -> None:
    deadline = time.monotonic() + patience_s
    while True:
        try:
            cursor.execute("BEGIN IMMEDIATE")
            try:
                orphans = _rebuild(cursor, table, ddl, keys)
                cursor.execute("COMMIT")
            except BaseException:
                cursor.execute("ROLLBACK")
                raise
            break
        except sqlite3.OperationalError as exc:
            if not is_sqlite_lock_error(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(random.uniform(*_RETRY_JITTER_S))
    if orphans:
        logger.warning(
            "Rebuilt %s with its delete cascade; left out %d row(s) whose parent no longer exists", table, orphans,
        )
    else:
        logger.info("Rebuilt %s with its delete cascade", table)


def heal_delete_cascades(cursor: sqlite3.Cursor, patience_s: float) -> None:
    """Rebuild every table that lacks a declared delete cascade. Never fails the open:
    a table that cannot be rebuilt is kept as it was and retried at the next writable open."""
    if cursor.connection.in_transaction:
        return
    stale = _tables_missing_a_cascade(cursor)
    if not stale:
        return
    # With foreign keys on, DROP TABLE would cascade into the tables that reference it.
    # The pragma is a no-op inside a transaction, so it is switched around them.
    cursor.execute("PRAGMA foreign_keys=OFF")
    try:
        for table, ddl, keys in stale:
            try:
                _rebuild_in_transaction(cursor, table, ddl, keys, patience_s)
            except Exception as exc:
                logger.warning(
                    "Could not add the delete cascade to %s; keeping the old table and retrying at the "
                    "next open. Deleting affected sessions fails until then: %s", table, exc,
                )
    finally:
        cursor.execute("PRAGMA foreign_keys=ON")
