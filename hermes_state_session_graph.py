"""Session-owned rows, derived from the schema's foreign keys.

A table is session-owned when a foreign key ties it to ``sessions``, directly or through another
session-owned table. Paths that move, export, import or recover a session ask here instead of keeping
a table list, so a new table is covered by declaring its foreign key. Runtime coordination state
(locks, leases) carries a ``session_id`` without a foreign key and is deliberately left out.

Table and column names interpolated into SQL here always come from the connection's own schema,
never from row data.
"""
from __future__ import annotations

import sqlite3
from functools import lru_cache
from typing import Any, Collection, Dict, List, Mapping, NamedTuple, Optional, Tuple

from hermes_state_common import SCHEMA_SQL

Rows = Dict[str, List[Dict[str, Any]]]

# Values that only mean something in the store that wrote them. ``messages.display_order`` points at a
# source message id; left NULL, the insert trigger recomputes it.
_STORE_LOCAL_COLUMNS = {"messages": ("display_order",)}


class Edge(NamedTuple):
    table: str
    column: str
    parent: str
    parent_column: str


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def session_dependents(conn) -> List[Edge]:
    """One ownership edge per session-owned table in *conn*'s schema, parents before children."""
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'sessions' "
        "AND sql NOT LIKE 'CREATE VIRTUAL%'")]
    keys = {table: conn.execute(f"PRAGMA foreign_key_list({_quote(table)})").fetchall() for table in tables}
    found: Dict[str, Edge] = {}
    parents = ["sessions"]
    for parent in parents:  # grows while iterating: breadth-first
        for table in tables:
            key = next((k for k in keys[table] if k[2] == parent), None)
            if key is not None and table not in found:
                found[table] = Edge(table, key[3], parent, key[4])
                parents.append(table)
    return list(found.values())


@lru_cache(maxsize=1)
def core_schema_dependents() -> Tuple[Edge, ...]:
    """The session-owned tables every store is born with. Lazily created ones (live surface state such
    as chat topic bindings) are not among them."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(SCHEMA_SQL)
        return tuple(session_dependents(conn))
    finally:
        conn.close()


def _owned_where(edges: Mapping[str, Edge], table: str) -> str:
    """WHERE clause (one bound session id) selecting *table*'s rows of that session."""
    edge = edges[table]
    if edge.parent == "sessions":
        return f"{_quote(edge.column)} = ?"
    return (f"{_quote(edge.column)} IN (SELECT {_quote(edge.parent_column)} FROM {_quote(edge.parent)} "
            f"WHERE {_owned_where(edges, edge.parent)})")


def export_dependents(
    conn, session_ids: Collection[str], tables: Optional[Collection[str]] = None,
) -> Dict[str, Rows]:
    """``{session_id: {table: rows}}`` for every session-owned table (or those in *tables*); tables
    without rows are omitted."""
    edges = {edge.table: edge for edge in session_dependents(conn)}
    selects = {table: f"SELECT * FROM {_quote(table)} WHERE {_owned_where(edges, table)} ORDER BY rowid"
               for table in edges if tables is None or table in tables}
    result: Dict[str, Rows] = {}
    for session_id in session_ids:
        found = {table: [dict(row) for row in conn.execute(sql, (session_id,))] for table, sql in selects.items()}
        result[session_id] = {table: rows for table, rows in found.items() if rows}
    return result


def count_dependents(conn, session_id: str) -> Dict[str, int]:
    edges = {edge.table: edge for edge in session_dependents(conn)}
    return {table: conn.execute(
        f"SELECT COUNT(*) FROM {_quote(table)} WHERE {_owned_where(edges, table)}", (session_id,)).fetchone()[0]
        for table in edges}


def insert_dependents(conn, session_id: str, rows: Rows, tables: Optional[Collection[str]] = None) -> None:
    """Insert exported *rows* as *session_id*'s. *rows* may be untrusted: only tables and columns of
    this schema are written, a direct reference is forced to *session_id*, and a nested row is dropped
    unless its parent belongs to that session. An existing row always wins (``OR IGNORE``), so callers
    that go on to delete the source must compare counts first. Row ids are reassigned."""
    edges = {edge.table: edge for edge in session_dependents(conn)}
    for table, edge in edges.items():
        if not rows.get(table) or (tables is not None and table not in tables):
            continue
        info = conn.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
        primary = [column for column in info if column[5]]
        skip = set(_STORE_LOCAL_COLUMNS.get(table, ()))
        if len(primary) == 1 and primary[0][2].upper() == "INTEGER":
            skip.add(primary[0][1])
        owned_keys = None
        if edge.parent != "sessions":
            owned_keys = {row[0] for row in conn.execute(
                f"SELECT {_quote(edge.parent_column)} FROM {_quote(edge.parent)} "
                f"WHERE {_owned_where(edges, edge.parent)}", (session_id,))}
        for row in rows[table]:
            if owned_keys is None:
                row = {**row, edge.column: session_id}
            elif row.get(edge.column) not in owned_keys:
                continue
            columns = [column[1] for column in info if column[1] in row and column[1] not in skip]
            conn.execute(
                f"INSERT OR IGNORE INTO {_quote(table)} ({', '.join(map(_quote, columns))}) "
                f"VALUES ({', '.join('?' for _ in columns)})", [row[column] for column in columns])


def delete_dependents(conn, session_id: str) -> None:
    """Delete every session-owned row of *session_id*, children first (not every table cascades)."""
    edges = {edge.table: edge for edge in session_dependents(conn)}
    for table in reversed(list(edges)):
        conn.execute(f"DELETE FROM {_quote(table)} WHERE {_owned_where(edges, table)}", (session_id,))
