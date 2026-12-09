"""Individually identified, versioned procedural records with deterministic lexical retrieval.

Every change is a new revision in ``procedure_versions``; nothing is ever deleted. Modifications are
compare-and-set on ``(procedure_id, revision)`` so two reviewers cannot overwrite each other.
Authoritative records live here, not in the Rust memory engine (see docs/research/trajectory-learning.md).
"""

from __future__ import annotations

import json
import math
import re
import uuid

if __package__:
    from .learning_db import LearningDB, now
else:
    from learning_db import LearningDB, now

STATES = ("active", "candidate", "inactive", "superseded")
_TOKEN = re.compile(r"[a-z0-9_]{2,}")
_STOP = frozenset("the a an and or of to in on for with is are be this that it as at by from when before after "
                  "use using then than not do does did should must can could into over also if any all each".split())


class StaleRevision(Exception):
    """The record changed since the evaluator read it; the operation must be re-derived, not forced."""


class UnknownProcedure(Exception):
    pass


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(str(text).lower()) if t not in _STOP]


def _j(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _record(row) -> dict:
    item = dict(row)
    for key in ("conditions", "exceptions"):
        item[key] = json.loads(item[key] or "[]")
    return item


class ProcedureStore:
    def __init__(self, db: LearningDB):
        self.db = db

    # ---- writes -------------------------------------------------------------------------------------------------

    def _write_version(self, conn, rec: dict, action: str, evidence, reason: str, job_id: str | None) -> None:
        conn.execute(
            "INSERT INTO procedure_versions(procedure_id, revision, action, title, guidance, topic, conditions, "
            "exceptions, state, validation_level, validation_status, confidence, evidence, reason, job_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rec["procedure_id"], rec["revision"], action, rec["title"], rec["guidance"], rec["topic"],
             _j(rec["conditions"]), _j(rec["exceptions"]), rec["state"], rec["validation_level"],
             rec["validation_status"], rec["confidence"], _j(evidence or []), reason, job_id, now()))

    def _save(self, conn, rec: dict, action: str, evidence, reason: str, job_id: str | None, *, insert=False) -> None:
        rec["updated_at"] = now()
        if insert:
            conn.execute(
                "INSERT INTO procedures(procedure_id, scope, topic, title, guidance, conditions, exceptions, state, "
                "validation_level, validation_status, confidence, revision, superseded_by, source, created_at, "
                "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["procedure_id"], rec["scope"], rec["topic"], rec["title"], rec["guidance"],
                 _j(rec["conditions"]), _j(rec["exceptions"]), rec["state"], rec["validation_level"],
                 rec["validation_status"], rec["confidence"], rec["revision"], rec.get("superseded_by"),
                 rec["source"], rec["created_at"], rec["updated_at"]))
        else:
            conn.execute(
                "UPDATE procedures SET topic=?, title=?, guidance=?, conditions=?, exceptions=?, state=?, "
                "validation_level=?, validation_status=?, confidence=?, revision=?, superseded_by=?, updated_at=? "
                "WHERE procedure_id=?",
                (rec["topic"], rec["title"], rec["guidance"], _j(rec["conditions"]), _j(rec["exceptions"]),
                 rec["state"], rec["validation_level"], rec["validation_status"], rec["confidence"], rec["revision"],
                 rec.get("superseded_by"), rec["updated_at"], rec["procedure_id"]))
        self._write_version(conn, rec, action, evidence, reason, job_id)

    def _current(self, conn, procedure_id: str, expected_revision: int | None) -> dict:
        row = conn.execute("SELECT * FROM procedures WHERE procedure_id=?", (procedure_id,)).fetchone()
        if row is None:
            raise UnknownProcedure(procedure_id)
        rec = _record(row)
        if expected_revision is None or rec["revision"] != expected_revision:
            raise StaleRevision(f"{procedure_id}: expected revision {expected_revision}, found {rec['revision']}")
        return rec

    def insert(self, *, scope: str, title: str, guidance: str, topic: str = "", conditions=(), exceptions=(),
               state: str = "candidate", validation_level: int = 4, validation_status: str = "pending",
               confidence: float = 0.0, evidence=(), reason: str = "", job_id: str | None = None,
               source: str = "trajectory", procedure_id: str | None = None, conn=None) -> dict:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        rec = {"procedure_id": procedure_id or "proc_" + uuid.uuid4().hex[:12], "scope": scope, "topic": topic,
               "title": title, "guidance": guidance, "conditions": list(conditions), "exceptions": list(exceptions),
               "state": state, "validation_level": validation_level, "validation_status": validation_status,
               "confidence": float(confidence), "revision": 1, "superseded_by": None, "source": source,
               "created_at": now()}
        if conn is not None:
            self._save(conn, rec, "insert", evidence, reason, job_id, insert=True)
        else:
            with self.db.write() as c:
                self._save(c, rec, "insert", evidence, reason, job_id, insert=True)
        return rec

    def update(self, procedure_id: str, expected_revision: int, *, action: str = "update", evidence=(),
               reason: str = "", job_id: str | None = None, conn=None, **changes) -> dict:
        """New revision. ``changes`` may set title, guidance, topic, conditions, exceptions, state, confidence,
        validation_level, validation_status, superseded_by. Raises StaleRevision when the record moved on."""
        allowed = {"title", "guidance", "topic", "conditions", "exceptions", "state", "confidence",
                   "validation_level", "validation_status", "superseded_by"}
        if set(changes) - allowed:
            raise ValueError(f"cannot change {sorted(set(changes) - allowed)}")
        if "state" in changes and changes["state"] not in STATES:
            raise ValueError(f"unknown state {changes['state']!r}")

        def run(c):
            rec = self._current(c, procedure_id, expected_revision)
            rec.update(changes)
            rec["revision"] += 1
            self._save(c, rec, action, evidence, reason, job_id)
            return rec

        if conn is not None:
            return run(conn)
        with self.db.write() as c:
            return run(c)

    def set_state(self, procedure_id: str, state: str, *, reason: str = "") -> dict:
        with self.db.write() as c:
            row = c.execute("SELECT revision FROM procedures WHERE procedure_id=?", (procedure_id,)).fetchone()
            if row is None:
                raise UnknownProcedure(procedure_id)
            return self.update(procedure_id, row["revision"], action=f"state:{state}", reason=reason, conn=c, state=state)

    def rollback(self, procedure_id: str, revision: int, *, reason: str = "rollback") -> dict:
        """Restore an earlier revision's content as a NEW revision; history is never rewritten."""
        with self.db.write() as c:
            old = c.execute("SELECT * FROM procedure_versions WHERE procedure_id=? AND revision=?",
                            (procedure_id, revision)).fetchone()
            cur = c.execute("SELECT revision FROM procedures WHERE procedure_id=?", (procedure_id,)).fetchone()
            if old is None or cur is None:
                raise UnknownProcedure(f"{procedure_id}@{revision}")
            return self.update(
                procedure_id, cur["revision"], action=f"rollback_to:{revision}", reason=reason, conn=c,
                title=old["title"], guidance=old["guidance"], topic=old["topic"],
                conditions=json.loads(old["conditions"]), exceptions=json.loads(old["exceptions"]),
                state=old["state"], validation_level=old["validation_level"],
                validation_status=old["validation_status"], confidence=old["confidence"], superseded_by=None)

    def record_conflict(self, procedure_id: str, revision: int, note: str, evidence, job_id: str | None) -> int:
        with self.db.write() as c:
            cur = c.execute(
                "INSERT INTO procedure_conflicts(procedure_id, procedure_revision, note, evidence, job_id, created_at) "
                "VALUES (?,?,?,?,?,?)", (procedure_id, revision, note, _j(evidence or []), job_id, now()))
            return cur.lastrowid

    # ---- reads --------------------------------------------------------------------------------------------------

    def get(self, procedure_id: str) -> dict | None:
        with self.db.read() as c:
            row = c.execute("SELECT * FROM procedures WHERE procedure_id=?", (procedure_id,)).fetchone()
        return _record(row) if row else None

    def history(self, procedure_id: str) -> list[dict]:
        with self.db.read() as c:
            rows = c.execute("SELECT * FROM procedure_versions WHERE procedure_id=? ORDER BY revision",
                             (procedure_id,)).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            for key in ("conditions", "exceptions", "evidence"):
                item[key] = json.loads(item[key] or "[]")
            out.append(item)
        return out

    def list(self, scopes=None, states=None, limit: int = 200) -> list[dict]:
        sql, params = "SELECT * FROM procedures WHERE 1=1", []
        if scopes is not None:
            sql += f" AND scope IN ({','.join('?' * len(scopes))})"
            params += list(scopes)
        if states is not None:
            sql += f" AND state IN ({','.join('?' * len(states))})"
            params += list(states)
        with self.db.read() as c:
            rows = c.execute(sql + " ORDER BY updated_at DESC LIMIT ?", (*params, limit)).fetchall()
        return [_record(r) for r in rows]

    def search(self, query: str, scopes, *, states=("active",), k: int = 8, min_score: float = 0.0) -> list[dict]:
        """Deterministic BM25 over title, topic, conditions and guidance of the records in ``scopes``.

        The scope filter is a hard SQL filter: a record outside ``scopes`` is never scored, so nothing leaks
        between users or projects whatever the query says. No model call.
        """
        scopes = list(scopes)
        if not scopes or not tokens(query):
            return []
        records = self.list(scopes=scopes, states=states, limit=2000)
        if not records:
            return []
        docs = [tokens(" ".join([r["title"], r["title"], r["topic"], " ".join(r["conditions"]), r["guidance"]]))
                for r in records]
        n, avg = len(docs), max(1.0, sum(map(len, docs)) / len(docs))
        df: dict[str, int] = {}
        for doc in docs:
            for term in set(doc):
                df[term] = df.get(term, 0) + 1
        q = set(tokens(query))
        scored = []
        for rec, doc in zip(records, docs):
            score, length = 0.0, len(doc)
            for term in q:
                tf = doc.count(term)
                if not tf:
                    continue
                idf = math.log(1 + (n + 1) / (df[term] + 0.5))  # stays positive for tiny corpora
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / avg))
            if score > min_score:
                scored.append({**rec, "score": score})
        scored.sort(key=lambda r: (-r["score"], r["procedure_id"]))
        return scored[:k]
