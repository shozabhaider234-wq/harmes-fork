"""Durable experience references, reviewed-span watermarks, review jobs and the token ledger.

Scheduling an evaluation, discovering a lesson and storing a procedure are separate steps here: this module
only knows the first. A job's reviewed span advances the watermark only when the evaluation finished (with or
without a lesson); a provider failure, a budget deferral or a crash leaves the span unreviewed.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid

if __package__:
    from .learning_db import LearningDB, now
else:
    from learning_db import LearningDB, now

DEFAULT_TRIGGERS = {
    "periodic_turns": 10,        # experimental starting point, not a tuned default
    "session_end": True,
    "events": ("verified_failure", "repeated_failures", "user_request", "agent_request", "after_failed_turn"),
    "repeated_failure_tools": 3,  # failing tool results inside one turn
}


def experience_id(session_id: str, message_end_id: int) -> str:
    return "exp_" + hashlib.sha256(f"{session_id}\0{message_end_id}".encode()).hexdigest()[:20]


class LearningJobs:
    def __init__(self, db: LearningDB):
        self.db = db

    # ---- experience references ---------------------------------------------------------------------------------

    def record_experience(self, session_id: str, scope: str, start_id: int, end_id: int, *, signals: dict | None = None,
                          evidence_refs=(), outcome: str = "unknown", outcome_source: str | None = None,
                          legacy_id: str | None = None) -> str:
        eid = experience_id(session_id, end_id)
        with self.db.write() as c:
            c.execute(
                "INSERT OR IGNORE INTO experience_refs(experience_id, session_id, message_start_id, message_end_id, "
                "scope, outcome, outcome_source, evidence_refs, signals, legacy_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (eid, session_id, start_id, end_id, scope, outcome, outcome_source,
                 json.dumps(list(evidence_refs)), json.dumps(signals or {}), legacy_id, now()))
        return eid

    def experiences(self, session_id: str, start_id: int = 0, end_id: int | None = None) -> list[dict]:
        with self.db.read() as c:
            rows = c.execute(
                "SELECT * FROM experience_refs WHERE session_id=? AND message_end_id>=? AND message_start_id<=? "
                "ORDER BY message_start_id", (session_id, start_id, end_id if end_id is not None else 2**62)).fetchall()
        return [dict(r) for r in rows]

    def set_outcome(self, eid: str, outcome: str, source: str, confidence: float | None, evidence=None) -> None:
        """Supporting evidence only: never a gate for review, and a human label is not overwritten."""
        with self.db.write() as c:
            c.execute(
                "UPDATE experience_refs SET outcome=?, outcome_source=?, outcome_confidence=? "
                "WHERE experience_id=? AND COALESCE(outcome_source,'') <> 'human'",
                (outcome, source, confidence, eid))

    def record_verification(self, session_id: str, name: str, passed: bool, message_end_id: int | None = None) -> None:
        with self.db.write() as c:
            c.execute("INSERT INTO verifications(session_id, message_end_id, name, passed, at) VALUES (?,?,?,?,?)",
                      (session_id, message_end_id, name, int(bool(passed)), now()))

    def verifications(self, session_id: str, start_id: int = 0, end_id: int | None = None) -> list[dict]:
        with self.db.read() as c:
            rows = c.execute(
                "SELECT name, passed, message_end_id FROM verifications WHERE session_id=? "
                "AND COALESCE(message_end_id, 0) BETWEEN ? AND ? ORDER BY id",
                (session_id, start_id, end_id if end_id is not None else 2**62)).fetchall()
        return [{"name": r["name"], "passed": bool(r["passed"]), "message_end_id": r["message_end_id"]} for r in rows]

    # ---- watermark and scheduling -------------------------------------------------------------------------------

    def state(self, session_id: str) -> dict | None:
        with self.db.read() as c:
            row = c.execute("SELECT * FROM session_state WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def note_turn(self, session_id: str, scope: str, last_id: int) -> dict:
        with self.db.write() as c:
            c.execute(
                "INSERT INTO session_state(session_id, scope, last_seen_id, turns_since_review, updated_at) "
                "VALUES (?,?,?,1,?) ON CONFLICT(session_id) DO UPDATE SET last_seen_id=MAX(last_seen_id, excluded.last_seen_id), "
                "turns_since_review=turns_since_review+1, updated_at=excluded.updated_at",
                (session_id, scope, last_id, now()))
            return dict(c.execute("SELECT * FROM session_state WHERE session_id=?", (session_id,)).fetchone())

    def enqueue(self, session_id: str, trigger: str, *, scope: str = "global") -> str | None:
        """Queue (or extend) the one pending job of a session. Returns its id, or None when nothing is unreviewed."""
        with self.db.write() as c:
            st = c.execute("SELECT * FROM session_state WHERE session_id=?", (session_id,)).fetchone()
            if st is None:
                return None
            running = c.execute("SELECT end_id FROM review_jobs WHERE session_id=? AND status='running'",
                                (session_id,)).fetchone()
            start = max(st["reviewed_through_id"], running["end_id"] if running else 0) + 1
            end = st["last_seen_id"]
            if end < start:
                return None
            queued = c.execute("SELECT * FROM review_jobs WHERE session_id=? AND status='queued'", (session_id,)).fetchone()
            if queued:
                triggers = list(dict.fromkeys([*json.loads(queued["triggers"]), trigger]))
                c.execute("UPDATE review_jobs SET end_id=MAX(end_id, ?), start_id=MIN(start_id, ?), triggers=?, "
                          "next_attempt_at=MIN(next_attempt_at, ?), updated_at=? WHERE job_id=?",
                          (end, start, json.dumps(triggers), now(), now(), queued["job_id"]))
                return queued["job_id"]
            job_id = "job_" + uuid.uuid4().hex[:12]
            c.execute("INSERT INTO review_jobs(job_id, session_id, scope, triggers, start_id, end_id, status, "
                      "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (job_id, session_id, scope, json.dumps([trigger]), start, end, "queued", now(), now()))
            return job_id

    def claim_next(self, *, at: float | None = None, session_id: str | None = None) -> dict | None:
        at = now() if at is None else at
        with self.db.write() as c:
            sql = "SELECT * FROM review_jobs WHERE status='queued' AND next_attempt_at<=?"
            params: list = [at]
            if session_id:
                sql += " AND session_id=?"
                params.append(session_id)
            for row in c.execute(sql + " ORDER BY created_at", params).fetchall():
                try:
                    c.execute("UPDATE review_jobs SET status='running', updated_at=? WHERE job_id=? AND status='queued'",
                              (now(), row["job_id"]))
                except sqlite3.IntegrityError:
                    continue  # another job of this session is running
                job = dict(row)
                job["triggers"] = json.loads(job["triggers"])
                job["feedback"] = json.loads(job["feedback"]) if job["feedback"] else None
                return job
        return None

    def recover_stale(self, stale_after: float = 900.0) -> int:
        """A job left 'running' by a crashed process goes back to the queue; its span was never marked reviewed."""
        with self.db.write() as c:
            stale = c.execute("SELECT job_id FROM review_jobs WHERE status='running' AND updated_at<?",
                              (now() - stale_after,)).fetchall()
            for row in stale:
                _requeue(c, row["job_id"], error="recovered after interrupted run")
            return len(stale)

    def finish(self, job_id: str, status: str, result: dict | None = None) -> None:
        """status 'done' or 'empty': the evaluation completed, so the span becomes reviewed."""
        if status not in {"done", "empty"}:
            raise ValueError(status)
        with self.db.write() as c:
            job = c.execute("SELECT * FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
            c.execute("UPDATE review_jobs SET status=?, result=?, error=NULL, updated_at=? WHERE job_id=?",
                      (status, json.dumps(result or {}), now(), job_id))
            c.execute("UPDATE session_state SET reviewed_through_id=MAX(reviewed_through_id, ?), updated_at=? "
                      "WHERE session_id=?", (job["end_id"], now(), job["session_id"]))
            c.execute("UPDATE session_state SET turns_since_review=(SELECT COUNT(*) FROM experience_refs "
                      "WHERE session_id=? AND message_start_id>?) WHERE session_id=?",
                      (job["session_id"], job["end_id"], job["session_id"]))
            c.execute("UPDATE experience_refs SET review_status='reviewed', reviewed_job_id=? "
                      "WHERE session_id=? AND message_end_id<=?", (job_id, job["session_id"], job["end_id"]))

    def fail(self, job_id: str, error: str, *, transient: bool, max_attempts: int = 3, base_backoff: float = 30.0) -> str:
        with self.db.write() as c:
            job = c.execute("SELECT attempts FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
            attempts = job["attempts"] + 1
            c.execute("UPDATE review_jobs SET attempts=? WHERE job_id=?", (attempts, job_id))
            if transient and attempts < max_attempts:
                status = "queued"
                _requeue(c, job_id, wait=base_backoff * (2 ** (attempts - 1)), error=error[:500])
            else:
                status = "failed"
                c.execute("UPDATE review_jobs SET status='failed', error=?, updated_at=? WHERE job_id=?",
                          (error[:500], now(), job_id))
        return status

    def defer(self, job_id: str, reason: str, *, retry_after: float = 3600.0) -> None:
        """Budget exhausted: the span stays unreviewed and the job is retried later, never dropped."""
        with self.db.write() as c:
            _requeue(c, job_id, wait=retry_after, error=reason)

    def refine_again(self, job_id: str, feedback: dict, *, max_refinements: int = 1) -> bool:
        """A candidate failed validation: keep the span unreviewed and re-evaluate with the failure as input, a
        bounded number of times. False when the bound is reached (the caller then finishes the job)."""
        with self.db.write() as c:
            job = c.execute("SELECT refinements FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
            if job["refinements"] >= max_refinements:
                return False
            c.execute("UPDATE review_jobs SET refinements=refinements+1, feedback=? WHERE job_id=?",
                      (json.dumps(feedback), job_id))
            _requeue(c, job_id)
        return True

    def get_job(self, job_id: str) -> dict | None:
        with self.db.read() as c:
            row = c.execute("SELECT * FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def jobs(self, session_id: str | None = None, limit: int = 50) -> list[dict]:
        with self.db.read() as c:
            rows = (c.execute("SELECT * FROM review_jobs WHERE session_id=? ORDER BY created_at DESC LIMIT ?", (session_id, limit))
                    if session_id else c.execute("SELECT * FROM review_jobs ORDER BY created_at DESC LIMIT ?", (limit,))).fetchall()
        return [dict(r) for r in rows]

    # ---- ledger and budgets -------------------------------------------------------------------------------------

    def add_ledger(self, kind: str, usage: dict, *, job_id: str | None = None, session_id: str | None = None,
                   latency_ms: int = 0) -> None:
        with self.db.write() as c:
            c.execute(
                "INSERT INTO learning_ledger(job_id, session_id, kind, input_tokens, cached_tokens, uncached_tokens, "
                "output_tokens, latency_ms, model, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (job_id, session_id, kind, int(usage.get("input_tokens", 0)), int(usage.get("cached_tokens", 0)),
                 int(usage.get("uncached_tokens", 0)), int(usage.get("output_tokens", 0)), latency_ms,
                 usage.get("model", ""), now()))

    def session_tokens(self, session_id: str) -> int:
        with self.db.read() as c:
            row = c.execute("SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS t FROM learning_ledger "
                            "WHERE session_id=?", (session_id,)).fetchone()
        return int(row["t"])

    def ledger_totals(self) -> dict:
        with self.db.read() as c:
            row = c.execute("SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens),0) AS input_tokens, "
                            "COALESCE(SUM(cached_tokens),0) AS cached_tokens, COALESCE(SUM(uncached_tokens),0) AS uncached_tokens, "
                            "COALESCE(SUM(output_tokens),0) AS output_tokens, COALESCE(SUM(latency_ms),0) AS latency_ms "
                            "FROM learning_ledger").fetchone()
        return dict(row)


def _requeue(c, job_id: str, *, wait: float = 0.0, error: str | None = None, extra: str = "", params=()) -> None:
    """Put a job back in the queue. When a newer queued job of the same session exists, fold this one into it
    (widest span, merged triggers) so the one-queued-job-per-session invariant holds and no span is lost."""
    job = c.execute("SELECT * FROM review_jobs WHERE job_id=?", (job_id,)).fetchone()
    other = c.execute("SELECT * FROM review_jobs WHERE session_id=? AND status='queued' AND job_id<>?",
                      (job["session_id"], job_id)).fetchone()
    if other is None:
        c.execute(f"UPDATE review_jobs SET status='queued', error=?, next_attempt_at=?, updated_at=?{extra} WHERE job_id=?",
                  (error, now() + wait, now(), *params, job_id))
        return
    triggers = list(dict.fromkeys([*json.loads(job["triggers"]), *json.loads(other["triggers"])]))
    c.execute("UPDATE review_jobs SET start_id=MIN(start_id, ?), end_id=MAX(end_id, ?), triggers=?, "
              "next_attempt_at=MIN(next_attempt_at, ?), refinements=MAX(refinements, ?), feedback=COALESCE(feedback, ?), "
              "updated_at=? WHERE job_id=?",
              (job["start_id"], job["end_id"], json.dumps(triggers), now() + wait, job["refinements"],
               job["feedback"], now(), other["job_id"]))
    c.execute("UPDATE review_jobs SET status='merged', error=?, updated_at=? WHERE job_id=?",
              (error, now(), job_id))


def due_triggers(options: dict, state: dict, signals: dict) -> list[str]:
    """Which configured triggers a just-finished turn fires. Pure and deterministic: no model call decides
    whether a model call is worthwhile. ``signals`` come from the turn's structural evidence."""
    merged = {**DEFAULT_TRIGGERS, **(options or {})}
    fired = []
    period = int(merged["periodic_turns"] or 0)
    if period > 0 and state["turns_since_review"] >= period:
        fired.append("periodic")
    events = set(merged["events"])
    if "verified_failure" in events and signals.get("verification_failed"):
        fired.append("verified_failure")
    if "repeated_failures" in events and signals.get("tool_failures", 0) >= int(merged["repeated_failure_tools"]):
        fired.append("repeated_failures")
    if "after_failed_turn" in events and signals.get("previous_turn_failed") and signals.get("user_followup"):
        fired.append("after_failed_turn")
    return fired
