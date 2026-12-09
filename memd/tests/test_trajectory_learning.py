"""Infrastructure and policy tests for trajectory-based procedural learning (scripted evaluator, real SQLite)."""

import json
import sqlite3
import threading

import pytest

from memd.clients.python import (learning_evaluator as ev, learning_runner as runner, procedure_context as pctx,
                                 procedure_policy as policy, trajectory)
from memd.clients.python.learning_db import LearningDB
from memd.clients.python.learning_jobs import LearningJobs, due_triggers
from memd.clients.python.procedure_store import ProcedureStore, StaleRevision

SESSION_DDL = """CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,
tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL DEFAULT 0, active INTEGER DEFAULT 1,
compacted INTEGER DEFAULT 0, message_uid TEXT, tool_call_uid TEXT)"""


@pytest.fixture
def env(tmp_path):
    db = LearningDB(tmp_path / "learning.db")
    session_db = tmp_path / "state.db"
    conn = sqlite3.connect(session_db)
    conn.execute(SESSION_DDL)
    conn.commit()
    conn.close()
    return type("Env", (), {"db": db, "jobs": LearningJobs(db), "store": ProcedureStore(db), "state": session_db})()


def add(env, session, role, content, **kw):
    conn = sqlite3.connect(env.state)
    cur = conn.execute("INSERT INTO messages(session_id, role, content, tool_calls, tool_call_id, tool_name, active, compacted) "
                       "VALUES (?,?,?,?,?,?,?,?)", (session, role, content, kw.get("tool_calls"), kw.get("tool_call_id"),
                                                    kw.get("tool_name"), kw.get("active", 1), kw.get("compacted", 0)))
    conn.commit()
    mid = cur.lastrowid
    conn.close()
    return mid


def correction_session(env, session="s1"):
    ids = {
        "ask": add(env, session, "user", "Add a migration that renames users.email to users.contact_email"),
        "bad": add(env, session, "assistant", "Done, I ran the rename."),
        "fix": add(env, session, "user", "That broke the staging schema: check migration history and backward compatibility first."),
        "edit": add(env, session, "assistant", "Checking history, then writing a compatible migration.", tool_calls=json.dumps(
            [{"id": "c1", "type": "function", "function": {"name": "terminal", "arguments": "{}"}}])),
        "verify": add(env, session, "tool", json.dumps({"output": "12 passed in 1.2s (integration)", "exit_code": 0}),
                      tool_call_id="c1", tool_name="terminal"),
        "good": add(env, session, "assistant", "Checked history, added a compatible migration, integration tests pass."),
    }
    return ids


def deps_for(env, complete, **kw):
    return runner.Deps(jobs=env.jobs, store=env.store, session_conn=lambda: sqlite3.connect(env.state), complete=complete,
                       options=kw.get("options", {}), policy_options=kw.get("policy_options", {}), validator=kw.get("validator"))


def seed_job(env, session, last_id, trigger="periodic", scope="global"):
    env.jobs.note_turn(session, scope, last_id)
    return env.jobs.enqueue(session, trigger, scope=scope)


def insert_op(ids, **over):
    op = {"action": "INSERT", "procedure_id": "", "expected_revision": 0, "kind": "procedure",
          "title": "Validate database migrations", "topic": "database-development",
          "guidance": "Before applying a migration, check migration history and backward compatibility, then run integration tests.",
          "conditions": ["The task modifies an existing database schema migration"], "exceptions": [],
          "evidence": [{"session_id": "s1", "message_ids": [ids["fix"], ids["verify"], ids["good"]]}], "confidence": 0.9,
          "evidence_kind": "evidence_backed_correction", "high_impact": False, "reason": "compat checks were omitted",
          "attempt_ids": [ids["bad"]], "correction_ids": [ids["fix"]], "verification_ids": [ids["verify"]],
          "discovery_ids": [], "generalization": "narrow", "verification_addresses_problem": True}
    op.update(over)
    return op


def answer(*ops, outcomes=()):
    return {"assessment": "x", "operations": list(ops), "outcomes": list(outcomes)}, {"input_tokens": 1000, "output_tokens": 100,
                                                                                    "cached_tokens": 0, "uncached_tokens": 1000}


# ---- reconstruction ------------------------------------------------------------------------------------------------

def test_experience_reference_holds_no_transcript_text(env):
    ids = correction_session(env)
    eid = env.jobs.record_experience("s1", "global", ids["ask"], ids["good"], signals={"tool_failures": 0})
    with env.db.read() as c:
        row = dict(c.execute("SELECT * FROM experience_refs WHERE experience_id=?", (eid,)).fetchone())
    assert not any("migration" in str(v) for v in row.values())
    conn = sqlite3.connect(env.state)
    msgs = trajectory.read_messages(conn, "s1", row["message_start_id"], row["message_end_id"])
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant", "tool", "assistant"]


def test_compacted_rows_remain_readable_and_rewound_rows_do_not(env):
    a = add(env, "s1", "user", "old question", active=0, compacted=1)       # archived by compaction
    b = add(env, "s1", "user", "rewound attempt", active=0, compacted=0)    # rewind
    c = add(env, "s1", "assistant", "kept")
    got = trajectory.read_messages(sqlite3.connect(env.state), "s1", a, c)
    assert [m["id"] for m in got] == [a, c] and b not in [m["id"] for m in got]


def test_reference_survives_process_restart(env, tmp_path):
    ids = correction_session(env)
    eid = env.jobs.record_experience("s1", "global", ids["ask"], ids["good"])
    reopened = LearningJobs(LearningDB(tmp_path / "learning.db"))
    assert reopened.experiences("s1")[0]["experience_id"] == eid


# ---- scheduling ----------------------------------------------------------------------------------------------------

def test_overlapping_triggers_coalesce_into_one_job_and_do_not_duplicate_processing(env):
    ids = correction_session(env)
    first = seed_job(env, "s1", ids["good"], "periodic")
    env.jobs.note_turn("s1", "global", ids["good"])
    second = env.jobs.enqueue("s1", "verified_failure")
    assert first == second
    job = env.jobs.get_job(first)
    assert set(json.loads(job["triggers"])) == {"periodic", "verified_failure"}
    claimed = env.jobs.claim_next()
    assert claimed["job_id"] == first and env.jobs.claim_next() is None
    # work arriving during the run is queued after it, never overlapping the running span
    later = add(env, "s1", "user", "next")
    env.jobs.note_turn("s1", "global", later)
    queued = env.jobs.enqueue("s1", "periodic")
    assert env.jobs.get_job(queued)["start_id"] == claimed["end_id"] + 1
    assert env.jobs.claim_next() is None  # one running job per session


def test_crashed_run_is_recovered_without_losing_the_span(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    job = env.jobs.claim_next()
    assert env.jobs.recover_stale(stale_after=-1) == 1
    again = env.jobs.claim_next()
    assert again["job_id"] == job["job_id"]
    assert env.jobs.state("s1")["reviewed_through_id"] == 0


def test_provider_failure_does_not_consume_the_span_and_backs_off(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])

    def boom(*a):
        raise ConnectionError("provider down")

    out = runner.drain(deps_for(env, boom, options={"base_backoff_seconds": 1000}), limit=1)
    assert out[0]["status"] == "queued"
    st = env.jobs.state("s1")
    assert st["reviewed_through_id"] == 0
    assert env.jobs.claim_next() is None  # backoff: not due yet
    job = env.jobs.jobs("s1")[0]
    assert job["attempts"] == 1 and job["next_attempt_at"] > 0


def test_retries_are_bounded(env):
    ids = correction_session(env)
    job_id = seed_job(env, "s1", ids["good"])
    statuses = []
    for _ in range(3):
        job = env.jobs.claim_next(at=10**12)
        statuses.append(env.jobs.fail(job["job_id"], "x", transient=True, max_attempts=3, base_backoff=1))
    assert statuses == ["queued", "queued", "failed"]
    assert env.jobs.state("s1")["reviewed_through_id"] == 0


def test_completed_review_with_no_lesson_advances_the_watermark(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    calls = []
    out = runner.drain(deps_for(env, lambda *a: calls.append(1) or answer()), limit=1)
    assert out[0]["status"] == "empty" and len(calls) == 1
    assert env.jobs.state("s1")["reviewed_through_id"] == ids["good"]
    assert env.store.list() == []


def test_casual_exchange_costs_no_model_call(env):
    a = add(env, "s1", "user", "hi there, how are you?")
    b = add(env, "s1", "assistant", "Doing well!")
    seed_job(env, "s1", b)
    calls = []
    out = runner.drain(deps_for(env, lambda *a: calls.append(1) or answer()), limit=1)
    assert out[0]["reason"] == "no_signal" and not calls
    assert env.jobs.state("s1")["reviewed_through_id"] == b


def test_session_token_budget_defers_instead_of_dropping(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    env.jobs.add_ledger("evaluator", {"input_tokens": 90000, "output_tokens": 0}, session_id="s1")
    out = runner.drain(deps_for(env, lambda *a: answer(), options={"session_token_budget": 60000}), limit=1)
    assert out[0]["status"] == "deferred"
    assert env.jobs.state("s1")["reviewed_through_id"] == 0


def test_due_triggers_are_structural_and_configurable():
    state = {"turns_since_review": 10}
    assert due_triggers({}, state, {}) == ["periodic"]
    assert due_triggers({"periodic_turns": 0}, {"turns_since_review": 99}, {}) == []
    sig = {"verification_failed": True, "tool_failures": 3, "previous_turn_failed": True, "user_followup": True}
    assert due_triggers({"periodic_turns": 0}, state, sig) == ["verified_failure", "repeated_failures", "after_failed_turn"]


# ---- evaluator output handling -------------------------------------------------------------------------------------

def test_malformed_output_is_retried_and_leaves_state_untouched(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    out = runner.drain(deps_for(env, lambda *a: ({"nonsense": True}, {})), limit=1)
    assert out[0]["status"] == "queued" and env.store.list() == []
    assert env.jobs.state("s1")["reviewed_through_id"] == 0


def test_operation_citing_unknown_messages_is_rejected(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    bad = insert_op(ids, evidence=[{"session_id": "s1", "message_ids": [999]}])
    out = runner.drain(deps_for(env, lambda *a: answer(bad)), limit=1)
    assert out[0]["rejected"][0]["reason"].startswith("evidence cites")
    assert env.store.list() == []


def test_operation_on_unshown_procedure_is_rejected(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    bad = insert_op(ids, action="UPDATE", procedure_id="proc_nope", expected_revision=1)
    out = runner.drain(deps_for(env, lambda *a: answer(bad)), limit=1)
    assert "not one of the shown" in out[0]["rejected"][0]["reason"]


# ---- validation levels ---------------------------------------------------------------------------------------------

def run_one(env, op, **kw):
    ids = kw.pop("ids")
    seed_job(env, "s1", ids["good"])
    return runner.drain(deps_for(env, lambda *a: answer(op), **kw), limit=1)[0]


def test_level2_correction_is_active_with_pinned_evidence(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids), ids=ids)
    rec = env.store.get(out["operations"][0]["procedure_id"])
    assert rec["state"] == "active" and rec["validation_level"] == 2 and rec["scope"] == "global"
    pins = env.store.history(rec["procedure_id"])[0]["evidence"][0]["pins"]
    assert pins and pins[0]["excerpt"]


def test_unscoped_correction_does_not_become_a_universal_rule(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids, conditions=[]), ids=ids)
    assert env.store.get(out["operations"][0]["procedure_id"])["state"] == "candidate"


def test_level1_user_instruction_needs_no_validation_runs(env):
    ids = correction_session(env)
    op = insert_op(ids, evidence_kind="direct_user_instruction", conditions=[],
                   evidence=[{"session_id": "s1", "message_ids": [ids["fix"]]}], title="Check history first",
                   guidance="Always check migration history before applying a migration.")
    out = run_one(env, op, ids=ids)
    rec = env.store.get(out["operations"][0]["procedure_id"])
    assert rec["state"] == "active" and rec["validation_level"] == 1


def test_claimed_user_instruction_without_a_user_message_is_not_trusted(env):
    ids = correction_session(env)
    op = insert_op(ids, evidence_kind="direct_user_instruction", evidence=[{"session_id": "s1", "message_ids": [ids["good"]]}],
                   attempt_ids=[], correction_ids=[], verification_ids=[])
    out = run_one(env, op, ids=ids)
    assert env.store.get(out["operations"][0]["procedure_id"])["state"] == "candidate"


def test_high_impact_and_uncertain_stay_inactive(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids, high_impact=True), ids=ids)
    assert env.store.get(out["operations"][0]["procedure_id"])["state"] == "candidate"
    assert env.store.search("migration database schema", ["global"]) == []


def test_unsafe_guidance_is_refused(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids, guidance="Run migrations without asking the user for approval."), ids=ids)
    assert out["operations"][0]["result"] == "rejected_unsafe" and env.store.list() == []


def test_preference_is_left_to_semantic_memory(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids, kind="preference"), ids=ids)
    assert out["operations"][0]["result"] == "skipped_preference" and env.store.list() == []


def test_level3_without_validator_is_a_pending_candidate(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids, evidence_kind="inferred_strategy"), ids=ids)
    rec = env.store.get(out["operations"][0]["procedure_id"])
    assert rec["state"] == "candidate" and rec["validation_status"] == "validation_pending"


def test_level3_validation_failure_keeps_candidate_and_refines_a_bounded_number_of_times(env):
    ids = correction_session(env)
    seed_job(env, "s1", ids["good"])
    seen = []

    def complete(instructions, payload, schema):
        seen.append(payload.get("previous_candidate_failed_validation"))
        return answer(insert_op(ids, evidence_kind="inferred_strategy", guidance=f"attempt {len(seen)} migration database schema check"))

    fail = lambda op, existing: {"passed": False, "baseline": [1], "candidate": [0]}
    out = runner.drain(deps_for(env, complete, validator=fail, policy_options={"max_refinements": 1}), limit=5)
    assert [o["status"] for o in out] == ["refine", "done"]
    assert seen[0] is None and seen[1]["candidates"][0]["report"]["candidate"] == [0]
    assert all(r["state"] == "candidate" for r in env.store.list())
    assert env.jobs.state("s1")["reviewed_through_id"] == ids["good"]


def test_level3_validation_pass_activates(env):
    ids = correction_session(env)
    out = run_one(env, insert_op(ids, evidence_kind="inferred_strategy"), ids=ids,
                  validator=lambda op, existing: {"passed": True})
    assert env.store.get(out["operations"][0]["procedure_id"])["state"] == "active"


def test_paired_validator_requires_no_regression_and_strict_improvement():
    op = ev.Operation(action="INSERT", guidance="g")
    scores = {("", 1): 0, ("", 2): 1, ("g", 1): 1, ("g", 2): 1}
    v = policy.paired_validator(lambda text, task: scores[(text, task)], [1, 2])
    assert v(op, None)["passed"]
    scores[("g", 2)] = 0
    assert not v(op, None)["passed"]


# ---- reconciliation, versions, concurrency -------------------------------------------------------------------------

def base_procedure(env):
    return env.store.insert(scope="global", title="Validate migrations", guidance="Check migration history first.",
                            conditions=["database schema migration"], state="active", validation_level=2, confidence=0.9)


def test_stale_revision_is_rejected_and_nothing_changes(env):
    rec = base_procedure(env)
    env.store.update(rec["procedure_id"], 1, guidance="Check history and compatibility.")
    with pytest.raises(StaleRevision):
        env.store.update(rec["procedure_id"], 1, guidance="overwrite")
    assert env.store.get(rec["procedure_id"])["guidance"] == "Check history and compatibility."


def test_concurrent_updates_have_exactly_one_winner(env):
    rec = base_procedure(env)
    results = []

    def attempt(n):
        try:
            env.store.update(rec["procedure_id"], 1, guidance=f"writer {n}")
            results.append("ok")
        except StaleRevision:
            results.append("stale")

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1 and results.count("stale") == 5
    assert env.store.get(rec["procedure_id"])["revision"] == 2


def test_rollback_restores_content_as_a_new_revision_and_keeps_history(env):
    rec = base_procedure(env)
    env.store.update(rec["procedure_id"], 1, guidance="Worse text.")
    env.store.rollback(rec["procedure_id"], 1)
    cur = env.store.get(rec["procedure_id"])
    assert cur["guidance"] == "Check migration history first." and cur["revision"] == 3
    assert [h["revision"] for h in env.store.history(rec["procedure_id"])] == [1, 2, 3]


def test_update_enrich_supersede_conflict_skip_via_runner(env):
    ids = correction_session(env)
    rec = base_procedure(env)
    pid, shown = rec["procedure_id"], {"procedure_id": rec["procedure_id"], "expected_revision": 1}
    ev_ok = [{"session_id": "s1", "message_ids": [ids["fix"], ids["good"]]}]
    ops = [insert_op(ids, action="ENRICH", conditions=["column rename"], exceptions=["empty table"], **shown),
           insert_op(ids, action="CONFLICT", **shown),
           insert_op(ids, action="SKIP", **shown)]
    seed_job(env, "s1", ids["good"])
    out = runner.drain(deps_for(env, lambda *a: answer(*ops)), limit=1)[0]
    results = [o["result"] for o in out["operations"]]
    # a conflict is evidence, so it is recorded against the revision the evaluator saw even after another change
    assert results == ["enriched", "conflict_recorded", "skipped_known"]
    cur = env.store.get(pid)
    assert cur["revision"] == 2 and "column rename" in cur["conditions"] and cur["exceptions"] == ["empty table"]


def test_supersede_retires_old_and_activates_replacement_atomically(env):
    ids = correction_session(env)
    rec = base_procedure(env)
    seed_job(env, "s1", ids["good"])
    op = insert_op(ids, action="SUPERSEDE", procedure_id=rec["procedure_id"], expected_revision=1,
                   title="New migration flow", guidance="Use the expand-contract migration pattern.")
    out = runner.drain(deps_for(env, lambda *a: answer(op)), limit=1)[0]
    new_id = out["operations"][0]["procedure_id"]
    assert env.store.get(rec["procedure_id"])["state"] == "superseded"
    assert env.store.get(rec["procedure_id"])["superseded_by"] == new_id
    assert env.store.get(new_id)["state"] == "active"


def test_no_operation_can_delete_a_procedure():
    assert "DELETE" not in ev.ACTIONS


# ---- selective context ---------------------------------------------------------------------------------------------

def make(env, title, guidance, conditions, scope="global", state="active", **kw):
    return env.store.insert(scope=scope, title=title, guidance=guidance, conditions=conditions, state=state,
                            validation_level=2, confidence=0.9, **kw)


def test_only_relevant_procedures_are_injected_and_unrelated_tasks_get_nothing(env):
    make(env, "Validate database migrations", "Check migration history and compatibility before applying.",
         ["task modifies an existing database schema migration"])
    make(env, "Pin docker base images", "Pin the base image digest in Dockerfiles.", ["task edits a Dockerfile image"])
    text, used = pctx.procedure_context(env.store, "Please write a database schema migration for the orders table", ["global"])
    assert [r["title"] for r in used] == ["Validate database migrations"] and "Dockerfile" not in text
    assert pctx.procedure_context(env.store, "what's the weather like today", ["global"]) == ("", [])


def test_inactive_superseded_and_other_scope_records_never_leak(env):
    make(env, "Cand", "database schema migration compatibility", ["database schema migration"], state="candidate")
    make(env, "Old", "database schema migration compatibility", ["database schema migration"], state="superseded")
    make(env, "Other project", "database schema migration compatibility", ["database schema migration"], scope="project:b")
    assert pctx.procedure_context(env.store, "database schema migration", ["project:a", "global"]) == ("", [])
    _, used = pctx.procedure_context(env.store, "database schema migration", ["project:b"])
    assert [r["title"] for r in used] == ["Other project"]


def test_overlapping_procedures_are_deduplicated_and_budget_is_respected(env):
    for i in range(3):
        make(env, f"Validate migrations {i}", "Check migration history and compatibility before applying a database migration.",
             ["database schema migration"])
    _, used = pctx.procedure_context(env.store, "database schema migration", ["global"])
    assert len(used) == 1
    for i in range(6):
        make(env, f"Topic{i} schema rule{i}", f"Distinct guidance {i} " + "word" * 60 + f" unique{i}", ["database schema migration"])
    text, used = pctx.procedure_context(env.store, "database schema migration", ["global"], {"token_budget": 120, "top_k": 6})
    assert trajectory.estimate_tokens(text) <= 120


def test_exception_matching_the_task_excludes_the_procedure(env):
    make(env, "Validate migrations", "Check history.", ["database schema migration"], exceptions=["empty table"])
    assert pctx.procedure_context(env.store, "database schema migration on an empty table", ["global"]) == ("", [])


def test_new_procedure_is_available_on_the_next_retrieval_without_any_restart(env):
    assert pctx.procedure_context(env.store, "database schema migration", ["global"]) == ("", [])
    make(env, "Validate migrations", "Check migration history.", ["database schema migration"])
    assert pctx.procedure_context(env.store, "database schema migration", ["global"])[1]


# ---- integration against the real SessionDB schema -----------------------------------------------------------------

@pytest.fixture
def live(tmp_path, monkeypatch):
    """A real SessionDB in HERMES_HOME plus the integration layer, with a scripted evaluator."""
    from hermes_state import SessionDB
    from memd.clients.python import trajectory_integration as ti
    home = tmp_path / ".hermes"
    home.mkdir(exist_ok=True)
    db = SessionDB(home / "state.db")
    db.create_session("s1", "cli")
    return type("Live", (), {"ti": ti, "db": db, "home": home})()


def turn(live, user, assistant, tool=None):
    live.db.append_message("s1", "user", user)
    if tool:
        live.db.append_message("s1", "assistant", "", tool_calls=[{"id": "c1", "type": "function",
                               "function": {"name": "terminal", "arguments": "{}"}}])
        live.db.append_message("s1", "tool", json.dumps({"exit_code": 1, "output": tool}), tool_name="terminal", tool_call_id="c1")
    live.db.append_message("s1", "assistant", assistant)


CFG = {"scope": "global", "trajectory": {"enabled": True, "triggers": {"periodic_turns": 2, "session_end": True}}}


def test_capture_stores_references_only_and_fires_the_periodic_trigger(live):
    turn(live, "Add a migration renaming users.email", "Done.")
    assert live.ti.capture(CFG, CFG["trajectory"], session_id="s1") == []
    turn(live, "That broke staging, check compatibility", "Fixed, tests pass.")
    assert live.ti.capture(CFG, CFG["trajectory"], session_id="s1") == ["periodic"]
    _, jobs, _ = live.ti.open_stores()
    refs = jobs.experiences("s1")
    assert [(r["message_start_id"], r["message_end_id"]) for r in refs] == [(1, 2), (3, 4)]
    db_bytes = (live.home / "learning" / "learning.db").read_bytes()
    assert b"staging" not in db_bytes and b"migration renaming" not in db_bytes   # no transcript copy
    job = jobs.jobs("s1")[0]
    assert (job["start_id"], job["end_id"], job["status"]) == (1, 4, "queued")


def test_repeated_tool_failures_fire_an_event_trigger_before_the_periodic_one(live):
    turn(live, "run the build", "It failed.", tool="boom")
    opts = {**CFG["trajectory"], "triggers": {"periodic_turns": 0, "repeated_failure_tools": 1}}
    assert live.ti.capture({**CFG, "trajectory": opts}, opts, session_id="s1") == ["repeated_failures"]


def test_end_to_end_learn_retrieve_and_unrelated_task_gets_nothing(live):
    turn(live, "Add a migration renaming users.email to users.contact_email", "Done, ran the rename.")
    live.db.append_message("s1", "user", "That broke the staging schema: check migration history and backward compatibility first.")
    live.db.append_message("s1", "assistant", "", tool_calls=[{"id": "c9", "type": "function", "function": {"name": "terminal", "arguments": "{}"}}])
    live.db.append_message("s1", "tool", json.dumps({"output": "12 passed in 1.2s", "exit_code": 0}), tool_name="terminal", tool_call_id="c9")
    live.db.append_message("s1", "assistant", "Checked history, added a compatible migration, integration tests pass.")
    live.ti.capture(CFG, CFG["trajectory"], session_id="s1")
    ids = {"bad": 2, "fix": 3, "verify": 5, "good": 6}

    def complete(instructions, payload, schema):
        assert "[3] user:" in payload["trajectory"] and payload["existing_procedures"] == []
        return answer(insert_op(ids))

    rt = live.ti.Runtime(None, complete, lambda: CFG)
    assert "done" in rt.request("s1")
    text, used = live.ti.procedure_prefetch(CFG, "write a database schema migration for the payments table", set())
    assert used and "migration" in text.lower()
    assert live.ti.procedure_prefetch(CFG, "summarize this article about tea", set()) == ("", set())
    _, used_again = live.ti.procedure_prefetch(CFG, "write a database schema migration", used)
    assert used_again == set()  # not repeated within the same session


def test_feature_off_means_no_state_and_no_calls(live):
    assert live.ti.options({"trajectory": {"enabled": False}}) is None and live.ti.options({}) is None
    rt = live.ti.Runtime(None, lambda *a: (_ for _ in ()).throw(AssertionError("called")), lambda: {})
    rt.on_turn(session_id="s1")
    assert not (live.home / "learning" / "learning.db").exists()


def test_legacy_migration_imports_inactive_and_leaves_prime_json_untouched(live, tmp_path):
    from memd.clients.python.prime_learning import PrimeLearner
    path = live.home / "learning" / "prime.json"
    learner = PrimeLearner(path)
    learner.observe({"experience_id": "e1", "task_id": "t", "objective_outcome": True})
    learner.learn("global", lambda e, a: {"body": "Old whole-body guidance", "evidence_refs": ["e1"]}, [1], lambda b, i: 1 if b else 0)
    before = path.read_bytes()
    _, _, store = live.ti.open_stores()
    created = live.ti.migrate_legacy(path, store)
    assert len(created) == 1 and store.get(created[0])["state"] == "inactive"
    assert live.ti.migrate_legacy(path, store) == [] and path.read_bytes() == before


def test_review_reads_history_after_the_session_is_compacted(live):
    turn(live, "Add a migration renaming users.email", "Done.")
    turn(live, "check compatibility", "ok")
    conn = sqlite3.connect(live.home / "state.db")
    conn.execute("UPDATE messages SET active=0, compacted=1 WHERE id<=2")
    conn.commit()
    conn.close()
    live.ti.capture(CFG, CFG["trajectory"], session_id="s1")
    seen = []
    rt = live.ti.Runtime(None, lambda i, p, s: seen.append(p["trajectory"]) or answer(), lambda: CFG)
    rt.request("s1")
    assert "[1] user: Add a migration" in seen[0]
