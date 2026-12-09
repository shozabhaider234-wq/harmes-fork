"""One SQLite file for trajectory-based procedural learning: references, jobs, procedures and the cost ledger.

It holds no conversation text. Experiences are ``(session_id, message range)`` references into the session
database; the only text kept is short pinned evidence excerpts on procedure versions (see ``procedure_store``).
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS experience_refs (
    experience_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    message_start_id INTEGER NOT NULL,
    message_end_id INTEGER NOT NULL,
    scope TEXT NOT NULL DEFAULT 'global',
    objective_id TEXT,
    outcome TEXT NOT NULL DEFAULT 'unknown',
    outcome_source TEXT,
    outcome_confidence REAL,
    evidence_refs TEXT NOT NULL DEFAULT '[]',
    signals TEXT NOT NULL DEFAULT '{}',
    review_status TEXT NOT NULL DEFAULT 'pending',
    reviewed_job_id TEXT,
    legacy_id TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS experience_refs_session ON experience_refs(session_id, message_start_id);

CREATE TABLE IF NOT EXISTS session_state (
    session_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL DEFAULT 'global',
    reviewed_through_id INTEGER NOT NULL DEFAULT 0,
    last_seen_id INTEGER NOT NULL DEFAULT 0,
    turns_since_review INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS review_jobs (
    job_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'global',
    triggers TEXT NOT NULL DEFAULT '[]',
    start_id INTEGER NOT NULL,
    end_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    refinements INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    error TEXT,
    feedback TEXT,
    result TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS review_jobs_status ON review_jobs(status, next_attempt_at);
CREATE UNIQUE INDEX IF NOT EXISTS review_jobs_one_running ON review_jobs(session_id) WHERE status = 'running';
CREATE UNIQUE INDEX IF NOT EXISTS review_jobs_one_queued ON review_jobs(session_id) WHERE status = 'queued';

CREATE TABLE IF NOT EXISTS learning_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    session_id TEXT,
    kind TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    uncached_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    model TEXT,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS learning_ledger_session ON learning_ledger(session_id);

CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    message_end_id INTEGER,
    name TEXT NOT NULL,
    passed INTEGER NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS verifications_session ON verifications(session_id);

CREATE TABLE IF NOT EXISTS procedures (
    procedure_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    guidance TEXT NOT NULL,
    conditions TEXT NOT NULL DEFAULT '[]',
    exceptions TEXT NOT NULL DEFAULT '[]',
    state TEXT NOT NULL,
    validation_level INTEGER NOT NULL DEFAULT 4,
    validation_status TEXT NOT NULL DEFAULT 'pending',
    confidence REAL NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    superseded_by TEXT,
    source TEXT NOT NULL DEFAULT 'trajectory',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS procedures_scope_state ON procedures(scope, state);

CREATE TABLE IF NOT EXISTS procedure_versions (
    procedure_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    action TEXT NOT NULL,
    title TEXT NOT NULL,
    guidance TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    conditions TEXT NOT NULL DEFAULT '[]',
    exceptions TEXT NOT NULL DEFAULT '[]',
    state TEXT NOT NULL,
    validation_level INTEGER NOT NULL DEFAULT 4,
    validation_status TEXT NOT NULL DEFAULT 'pending',
    confidence REAL NOT NULL DEFAULT 0,
    evidence TEXT NOT NULL DEFAULT '[]',
    reason TEXT,
    job_id TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (procedure_id, revision)
);

CREATE TABLE IF NOT EXISTS procedure_conflicts (
    conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
    procedure_id TEXT NOT NULL,
    procedure_revision INTEGER NOT NULL,
    note TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '[]',
    job_id TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL
);
"""


def now() -> float:
    return time.time()


class LearningDB:
    """Thin per-call connection factory. WAL plus an immediate write lock makes concurrent workers safe."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.executescript(_SCHEMA)  # executescript manages its own transaction
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def read(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self):
        """One atomic transaction that takes the write lock first, so read-modify-write cycles cannot interleave."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        finally:
            conn.close()
