"""Run one review job: gate, gather, evaluate once, apply decided operations, account for cost.

Provider failures, budget limits and malformed answers leave the reviewed span untouched; only a completed
evaluation (with or without a lesson) advances the watermark.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Callable

if __package__:
    from . import learning_evaluator as ev
    from . import procedure_policy as policy
    from .learning_jobs import LearningJobs
    from .procedure_store import ProcedureStore, tokens
    from .trajectory import read_messages, render_trajectory
else:
    import learning_evaluator as ev
    import procedure_policy as policy
    from learning_jobs import LearningJobs
    from procedure_store import ProcedureStore, tokens
    from trajectory import read_messages, render_trajectory

logger = logging.getLogger(__name__)

DEFAULTS = {
    "max_review_input_tokens": 6000,   # per review, trajectory part
    "session_token_budget": 60000,     # all learning calls of one session
    "related_procedures": 6,
    "context_messages": 14,           # earlier messages of the same session shown for linking feedback to its attempt
    "context_tokens": 1500,
    "related_memories": 4,
    "max_attempts": 3,
    "base_backoff_seconds": 30.0,
    # A session-end or periodic review of ONE user turn that used a tool is called only when the turn's structural record shows
    # something to learn from (tool failure, verification failure, an earlier failed turn, a user follow-up, or a multi-step
    # workflow). False restores the earlier rule (any tool work). Event triggers and sessions of two or more user turns are unaffected.
    "single_turn_signal_gate": True,
    "workflow_tool_calls": 3,
}


@dataclass
class Deps:
    jobs: LearningJobs
    store: ProcedureStore
    session_conn: Callable[[], object]                       # opens a read-only connection on the session database
    complete: Callable[[str, dict, dict], tuple[dict, dict]]  # (instructions, payload, schema) -> (parsed, usage)
    memory_lookup: Callable[[str, int], list] | None = None   # query, k -> short memory strings
    validator: Callable | None = None
    options: dict = field(default_factory=dict)
    policy_options: dict = field(default_factory=dict)


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (ev.MalformedOutput, TimeoutError, ConnectionError)):
        return True
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return isinstance(status, int) and (status in (408, 409, 429) or status >= 500)


def _signals(experiences: list[dict]) -> list[dict]:
    found = []
    for e in experiences:
        raw = e.get("signals")
        try:
            found.append(json.loads(raw) if isinstance(raw, str) else dict(raw or {}))
        except (TypeError, ValueError):
            found.append({})
    return found


def worth_evaluating(messages: list[dict], triggers: list[str], experiences: list[dict], *,
                     single_turn_signal_gate: bool = False, workflow_tool_calls: int = 3) -> bool:
    """Free pre-gate: an event trigger always passes; a periodic or session-end review needs either tool work
    or at least two user turns (a correction needs something to correct). Single casual exchanges cost nothing.

    With ``single_turn_signal_gate`` a single user turn that merely used a tool also needs a structural signal from its
    recorded experience: a tool or verification failure, a failed previous turn, a user follow-up or at least
    ``workflow_tool_calls`` tool calls. Experiences without a record keep the earlier rule."""
    if any(t not in ("periodic", "session_end") for t in triggers):
        return True
    user_turns = sum(1 for m in messages if m.get("role") == "user")
    tool_work = any(m.get("role") == "tool" for m in messages)
    if user_turns >= 2:
        return True
    if not tool_work:
        return False
    if not single_turn_signal_gate or not experiences:
        return True
    return any(sig.get("tool_failures", 0) or sig.get("verification_failed") or sig.get("previous_turn_failed")
               or sig.get("user_followup") or sig.get("tool_calls", 0) >= workflow_tool_calls or not sig
               for sig in _signals(experiences))


def _query(messages: list[dict]) -> str:
    text = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    return text[:1500]


def run_job(deps: Deps, job: dict) -> dict:
    """Execute a claimed job. Always settles it (finish, fail, defer or refine) and returns a summary."""
    opts = {**DEFAULTS, **deps.options}
    jobs, store = deps.jobs, deps.store
    job_id, session_id = job["job_id"], job["session_id"]
    try:
        if jobs.session_tokens(session_id) >= int(opts["session_token_budget"]):
            jobs.defer(job_id, "session token budget exhausted")
            return {"status": "deferred", "reason": "session_budget"}
        conn = deps.session_conn()
        try:
            messages = read_messages(conn, session_id, job["start_id"], job["end_id"])
        finally:
            getattr(conn, "close", lambda: None)()
        experiences = jobs.experiences(session_id, job["start_id"], job["end_id"])
        if not messages:
            jobs.finish(job_id, "empty", {"reason": "evidence_unavailable"})
            return {"status": "empty", "reason": "evidence_unavailable"}
        if not worth_evaluating(messages, job["triggers"], experiences, single_turn_signal_gate=bool(opts["single_turn_signal_gate"]),
                                workflow_tool_calls=int(opts["workflow_tool_calls"])):
            jobs.finish(job_id, "empty", {"reason": "no_signal"})
            return {"status": "empty", "reason": "no_signal", "model_calls": 0}

        text, included = render_trajectory(messages, token_budget=int(opts["max_review_input_tokens"]))
        earlier, earlier_ids = [], []
        if int(opts["context_messages"]) > 0 and job["start_id"] > 1:
            conn = deps.session_conn()
            try:
                lo = max(1, job["start_id"] - int(opts["context_messages"]))
                earlier = read_messages(conn, session_id, lo, job["start_id"] - 1)
            finally:
                getattr(conn, "close", lambda: None)()
            if earlier:
                earlier_text, earlier_ids = render_trajectory(earlier, token_budget=int(opts["context_tokens"]))
        query = _query([*earlier, *messages])  # the original task usually sits in the earlier context
        related = store.search(query, [job["scope"]], states=("active", "candidate"), k=int(opts["related_procedures"]))
        # Active records and inactive candidates can be revised (a candidate is completed by later evidence).
        known = {r["procedure_id"]: r["revision"] for r in related if r["state"] in ("active", "candidate")}
        memories = []
        if deps.memory_lookup is not None:
            try:
                memories = list(deps.memory_lookup(query, int(opts["related_memories"])))[: int(opts["related_memories"])]
            except Exception:
                logger.warning("memory lookup failed during learning review", exc_info=True)
        payload = {
            "session_id": session_id,
            "triggers": job["triggers"],
            "earlier_context": earlier_text if earlier else "",
            "trajectory": text,
            "outcome_notes": [{"experience_id": e["experience_id"], "outcome": e["outcome"],
                               "source": e["outcome_source"], "confidence": e["outcome_confidence"]}
                              for e in experiences if e["outcome"] != "unknown"],
            "verifier_results": jobs.verifications(session_id, job["start_id"], job["end_id"]),
            "experience_ids": [e["experience_id"] for e in experiences],
            "related_memories": memories,
            "existing_procedures": [{"procedure_id": r["procedure_id"], "revision": r["revision"], "state": r["state"],
                                     "title": r["title"], "guidance": r["guidance"], "conditions": r["conditions"],
                                     "exceptions": r["exceptions"]} for r in related],
        }
        if job.get("feedback"):
            payload["previous_candidate_failed_validation"] = job["feedback"]
        started = time.monotonic()
        parsed, usage = deps.complete(ev.INSTRUCTIONS, payload, ev.SCHEMA)
        jobs.add_ledger("evaluator", usage, job_id=job_id, session_id=session_id,
                        latency_ms=int((time.monotonic() - started) * 1000))
        ops, rejected, outcomes = ev.parse(parsed, session_id=session_id, valid_message_ids=set(included) | set(earlier_ids), known=known,
                                           known_experiences={e["experience_id"] for e in experiences})
        for eid, item in outcomes.items():
            if item["confidence"] >= 0.6:
                jobs.set_outcome(eid, item["outcome"], "evaluator", float(item["confidence"]))
        results, failed_validation = [], []
        harness = payload["verifier_results"]
        decide_messages = [*earlier, *messages]
        for op in ops:
            existing = store.get(op.procedure_id) if op.procedure_id else None
            decision = policy.decide(op, decide_messages, deps.policy_options, deps.validator, existing, harness)
            outcome = policy.apply(store, op, decision, scope=job["scope"], messages=decide_messages,
                                   session_id=session_id, job_id=job_id)
            if decision.report is not None:
                outcome["validation"] = decision.report
                jobs.add_ledger("validation", {}, job_id=job_id, session_id=session_id)
            results.append(outcome)
            if decision.status == "validation_failed":
                failed_validation.append({"title": op.title, "guidance": op.guidance, "report": decision.report})
        summary = {"assessment": str(parsed.get("assessment", ""))[:300], "operations": results, "rejected": rejected}
        if failed_validation and jobs.refine_again(job_id, {"candidates": failed_validation},
                                                   max_refinements=int(deps.policy_options.get("max_refinements", 1))):
            return {"status": "refine", **summary}
        status = "done" if any(r["result"].startswith(("inserted_active", "updated", "enriched", "superseded"))
                               for r in results) or results else "empty"
        jobs.finish(job_id, status, summary)
        return {"status": status, **summary}
    except Exception as exc:
        transient = is_transient(exc)
        logger.warning("learning review %s failed (%s)", job_id, type(exc).__name__, exc_info=True)
        final = jobs.fail(job_id, f"{type(exc).__name__}: {exc}", transient=transient,
                          max_attempts=int(opts["max_attempts"]), base_backoff=float(opts["base_backoff_seconds"]))
        return {"status": final, "error": type(exc).__name__}


def drain(deps: Deps, *, session_id: str | None = None, limit: int = 5) -> list[dict]:
    """Run due jobs one at a time (the unique-running index keeps a session to one worker)."""
    deps.jobs.recover_stale()
    out = []
    for _ in range(limit):
        job = deps.jobs.claim_next(session_id=session_id)
        if job is None:
            break
        out.append({"job_id": job["job_id"], **run_job(deps, job)})
    return out
