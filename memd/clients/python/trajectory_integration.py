"""Hermes wiring for trajectory-based procedural learning (off unless ``learning.prime.trajectory.enabled``).

Capture writes a lightweight reference per turn and nothing else; a background worker runs the single-call
evaluator when a trigger fires. Retrieval is deterministic and attached to the user message through prefetch.
Existing Prime behaviour (``prime.json``, labels, whole-body guidance) is unchanged when this is off.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path

from hermes_constants import get_hermes_home

if __package__:
    from . import learning_runner as runner
    from . import procedure_context as pctx
    from .learning_db import LearningDB
    from .learning_jobs import DEFAULT_TRIGGERS, LearningJobs, due_triggers
    from .procedure_policy import paired_validator
    from .procedure_store import ProcedureStore
    from .trajectory import last_message_id, signals_for_turn, read_messages
else:
    import learning_runner as runner
    import procedure_context as pctx
    from learning_db import LearningDB
    from learning_jobs import DEFAULT_TRIGGERS, LearningJobs, due_triggers
    from procedure_policy import paired_validator
    from procedure_store import ProcedureStore
    from trajectory import last_message_id, signals_for_turn, read_messages

logger = logging.getLogger(__name__)
DB_NAME = "learning.db"
_workers: dict[str, threading.Lock] = {}
_workers_guard = threading.Lock()


def db_path() -> Path:
    return get_hermes_home() / "learning" / DB_NAME


def options(prime_config: dict | None) -> dict | None:
    """The trajectory options in force, or None when the feature is off."""
    value = (prime_config or {}).get("trajectory")
    if not isinstance(value, dict) or value.get("enabled", False) is not True:
        return None
    return value


def scope_of(prime_config: dict) -> str:
    scope = prime_config.get("scope", "global")
    return scope.strip() if isinstance(scope, str) and scope.strip() else "global"


def open_stores() -> tuple[LearningDB, LearningJobs, ProcedureStore]:
    db = LearningDB(db_path())
    return db, LearningJobs(db), ProcedureStore(db)


def _session_conn():
    path = (get_hermes_home() / "state.db").resolve()
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def capture(prime_config: dict, opts: dict, **event) -> list[str]:
    """After a turn: record its reference, note progress and, when a trigger fires, queue a review. Returns the
    fired triggers. Never calls a model and never copies conversation text."""
    session_id = str(event.get("session_id") or "")
    if not session_id or str(event.get("task_id") or "").startswith("hermes-harness:"):
        return []
    scope = scope_of(prime_config)
    _, jobs, _ = open_stores()
    state = jobs.state(session_id)
    previous_end = state["last_seen_id"] if state else 0
    conn = _session_conn()
    try:
        end = last_message_id(conn, session_id)
        if end <= previous_end:
            return []
        start = previous_end + 1
        messages = read_messages(conn, session_id, start, end)
    finally:
        conn.close()
    previous_failed = False
    if state:
        prior = jobs.experiences(session_id, max(0, previous_end - 1), previous_end)
        previous_failed = bool(prior) and json.loads(prior[-1]["signals"] or "{}").get("turn_status") in ("failed", "interrupted")
    status = "interrupted" if event.get("interrupted") else "failed" if event.get("failed") else "completed"
    verification = event.get("verification") if isinstance(event.get("verification"), list) else None
    signals = signals_for_turn(messages, status=status, previous_failed=previous_failed, verification=verification)
    refs = [m["tool_call_id"] for m in messages if m.get("role") == "tool" and m.get("tool_call_id")]
    jobs.record_experience(session_id, scope, start, end, signals=signals, evidence_refs=refs)
    for item in verification or ():
        if isinstance(item, dict) and "name" in item and "passed" in item:
            jobs.record_verification(session_id, str(item["name"]), bool(item["passed"]), end)
    state = jobs.note_turn(session_id, scope, end)
    fired = due_triggers(opts.get("triggers"), state, signals)
    for trigger in fired:
        jobs.enqueue(session_id, trigger, scope=scope)
    return fired


class Runtime:
    """Owns the completion route and the background worker for one profile process."""

    def __init__(self, ctx, complete, prime_config_fn, provider=None):
        self.ctx, self.complete, self.prime_config_fn, self.provider = ctx, complete, prime_config_fn, provider

    def deps(self, opts: dict, prime_config: dict) -> runner.Deps:
        db, jobs, store = open_stores()
        validator = None
        tasks = prime_config.get("validation_tasks") or []
        if (opts.get("validation", {}) or {}).get("level3", "paired") == "paired" and tasks and self.ctx is not None:
            from . import prime_integration as pi
            validator = paired_validator(lambda guidance, task: pi.score_guidance(self.ctx, guidance, task), tasks)
        return runner.Deps(jobs=jobs, store=store, session_conn=_session_conn, complete=self.complete,
                           memory_lookup=self._memory_lookup, validator=validator,
                           options={k: v for k, v in opts.items() if k in runner.DEFAULTS},
                           policy_options=opts.get("validation", {}) or {})

    def _memory_lookup(self, query: str, k: int) -> list[str]:
        lookup = getattr(self.provider, "search_memories", None)
        return list(lookup(query, k)) if callable(lookup) else []

    def start(self, session_id: str | None = None) -> None:
        """Run due jobs on a background thread; a second call while one is draining returns immediately."""
        prime_config = self.prime_config_fn()
        opts = options(prime_config)
        if opts is None:
            return
        key = str(get_hermes_home())
        with _workers_guard:
            lock = _workers.setdefault(key, threading.Lock())
        if not lock.acquire(blocking=False):
            return

        def work():
            # Not a daemon thread (see below): a one-shot process such as `hermes chat -q` would otherwise exit
            # mid-evaluation and leave the job 'running' until crash recovery requeues it. Exit waits for it,
            # bounded by the model call timeout.
            try:
                runner.drain(self.deps(opts, prime_config), session_id=session_id)
            except Exception:
                logger.warning("trajectory learning worker failed", exc_info=True)
            finally:
                lock.release()

        from agent.memory_provider import spawn_context_thread
        spawn_context_thread(work, name="hermes-trajectory-learning", daemon=False).start()

    def on_turn(self, **event) -> None:
        prime_config = self.prime_config_fn()
        opts = options(prime_config)
        if opts is None:
            return
        try:
            if capture(prime_config, opts, **event):
                self.start(str(event.get("session_id") or ""))
        except Exception:
            logger.warning("trajectory capture failed", exc_info=True)

    def on_session_end(self, **event) -> None:
        """Session-end trigger: whatever no review has covered yet, including after a periodic gap."""
        prime_config = self.prime_config_fn()
        opts = options(prime_config)
        session_id = str(event.get("session_id") or "")
        if opts is None or not session_id or not (opts.get("triggers", {}) or DEFAULT_TRIGGERS).get("session_end", True):
            return
        try:
            _, jobs, _ = open_stores()
            if jobs.enqueue(session_id, "session_end", scope=scope_of(prime_config)):
                self.start(session_id)
        except Exception:
            logger.warning("trajectory session-end trigger failed", exc_info=True)

    def request(self, session_id: str, trigger: str = "user_request") -> str:
        """Manual or agent-requested learning. Runs synchronously and reports what happened."""
        prime_config = self.prime_config_fn()
        opts = options(prime_config)
        if opts is None:
            return "Trajectory learning is off; set learning.prime.trajectory.enabled: true."
        _, jobs, _ = open_stores()
        if jobs.enqueue(session_id, trigger, scope=scope_of(prime_config)) is None:
            return "Nothing unreviewed in this session."
        out = runner.drain(self.deps(opts, prime_config), session_id=session_id)
        if not out:
            return "A review is already running or waiting for its retry time."
        return "; ".join(f"{o['job_id']}: {o['status']}" + (f" ({len(o.get('operations', []))} operations)" if "operations" in o else "")
                         for o in out)


def procedure_prefetch(prime_config: dict, query: str, delivered: set) -> tuple[str, set]:
    """Selected procedures for one user message; ``delivered`` keeps one from being repeated in a session."""
    opts = options(prime_config)
    if opts is None or not str(query or "").strip():
        return "", set()
    scope = scope_of(prime_config)
    scopes = list(dict.fromkeys([scope, "global"]))
    _, _, store = open_stores()
    text, used = pctx.procedure_context(store, query, scopes, opts.get("context"), delivered=frozenset(delivered))
    return text, {r["procedure_id"] for r in used}


def migrate_legacy(prime_path: Path, store: ProcedureStore) -> list[str]:
    """Import each scope's active ``prime.json`` guidance body as ONE inactive record (reversible, reviewable).
    Nothing in ``prime.json`` is modified or removed."""
    if not prime_path.exists():
        return []
    data = json.loads(prime_path.read_text(encoding="utf-8"))
    created = []
    for scope, state in (data.get("scopes") or {}).items():
        version = next((v for v in state.get("versions", []) if v.get("version") == state.get("active_version")), None)
        if not version:
            continue
        key = f"legacy:{scope}:v{version['version']}"
        if any(r["source"] == key for r in store.list(scopes=[scope])):
            continue
        rec = store.insert(scope=scope, title=f"Legacy guidance ({scope}) v{version['version']}", guidance=version["body"][:4000],
                           state="inactive", validation_level=3, validation_status="legacy_validated",
                           evidence=version.get("evidence_refs", []), reason="imported from prime.json", source=key)
        created.append(rec["procedure_id"])
    return created
