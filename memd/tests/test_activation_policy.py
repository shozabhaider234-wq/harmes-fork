"""Activation policy accuracy: which evaluator operations may become ACTIVE, measured as incorrect activations and
incorrect rejections over labelled cases. The policy is deterministic; semantic judgements (temporary instruction,
changed requirement) belong to the evaluator and are covered by the real-model benchmark, with the policy's reliance on
the evaluator characterised here explicitly."""

import json
import sqlite3

import pytest

from memd.clients.python import learning_evaluator as ev, learning_runner as runner, procedure_policy as policy
from memd.clients.python.learning_db import LearningDB
from memd.clients.python.learning_jobs import LearningJobs
from memd.clients.python.procedure_store import ProcedureStore
from memd.clients.python.trajectory import tool_outcome


def msg(i, role, content="", **kw):
    return {"id": i, "role": role, "content": content, **kw}


def tool_ok(i, out="3 passed in 0.1s"):
    return msg(i, "tool", json.dumps({"output": out, "exit_code": 0}))


def tool_bad(i, out="1 failed"):
    return msg(i, "tool", json.dumps({"output": out, "exit_code": 1}))


# 1 ask, 2 attempt, 3 attempt result (fails), 4 correction, 5 corrective edit, 6 verify ok, 7 summary,
# 8 pre-correction passing run, 9 later failing run, 10 observation (api behaviour), 11 later verify ok
BASE = [msg(1, "user", "Do the task"), msg(2, "assistant", "attempt"), tool_bad(3), msg(4, "user", "That is wrong, do X"),
        msg(5, "assistant", "fixing"), tool_ok(6), msg(7, "assistant", "done"), tool_ok(8, "5 passed in 0.2s"),
        tool_bad(9, "Traceback (most recent call last): boom"), tool_bad(10, "ThrottledError raised on call 4"), tool_ok(11)]


def op(**over):
    base = dict(action="INSERT", title="T", guidance="Do X when Y.", conditions=["task involves Y"], confidence=0.9,
                evidence_kind="evidence_backed_correction", high_impact=False, attempt_ids=[2, 3], correction_ids=[4],
                verification_ids=[6], discovery_ids=[], generalization="narrow", verification_addresses_problem=True)
    base.update(over)
    o = ev.Operation(**base)
    o.evidence = [{"session_id": "s", "message_ids": sorted({*o.attempt_ids, *o.correction_ids, *o.verification_ids, *o.discovery_ids})}]
    return o


# (name, operation, messages, harness, should_be_active)
CASES = [
    ("correction_then_verified_success", op(), BASE, (), True),
    ("correction_without_verification", op(verification_ids=[]), BASE, (), False),
    ("correction_verification_is_failing", op(verification_ids=[9]), BASE, (), False),
    ("tests_pass_but_unrelated", op(verification_addresses_problem=False), BASE, (), False),
    ("tests_passed_before_the_feedback", op(verification_ids=[3], attempt_ids=[2]), [BASE[0], BASE[1], tool_ok(3), *BASE[3:]], (), False),
    ("no_corrective_work_between_feedback_and_verification", op(verification_ids=[6]), [m for m in BASE if m["id"] not in (5, 7)], (), False),
    ("verification_then_final_failure", op(verification_ids=[6]), [m for m in BASE if m["id"] not in (8, 9, 10, 11)] + [tool_bad(12, "AssertionError")], (), False),
    ("a_failing_cleanup_in_the_middle_does_not_undo_a_verified_fix", op(verification_ids=[6]), BASE, (), True),
    ("passing_check_plus_zero_match_search_is_verified",
     op(verification_ids=[6, 12]), [*BASE[:11], msg(12, "tool", json.dumps({"total_count": 0}))], (), True),
    ("zero_match_search_alone_is_not_verification",
     op(verification_ids=[12]), [*BASE[:11], msg(12, "tool", json.dumps({"total_count": 0}))], (), False),
    ("feedback_not_linked_to_an_attempt", op(attempt_ids=[]), BASE, (), False),
    ("feedback_precedes_the_attempt", op(attempt_ids=[5], correction_ids=[4]), BASE, (), False),
    ("feedback_cites_a_non_user_message", op(correction_ids=[2]), BASE, (), False),
    ("verifier_reported_failure", op(), BASE, ({"name": "v", "passed": False, "message_end_id": 7},), False),
    ("verifier_failure_then_pass", op(), BASE, ({"name": "v", "passed": False, "message_end_id": 5}, {"name": "v", "passed": True, "message_end_id": 7}), True),
    ("unsupported_generalization", op(generalization="broad"), BASE, (), False),
    ("unscoped_correction", op(conditions=[]), BASE, (), False),
    ("low_confidence_correction", op(confidence=0.65), BASE, (), False),
    ("high_impact_guidance", op(high_impact=True), BASE, (), False),
    ("uncertain_kind", op(evidence_kind="uncertain"), BASE, (), False),
    ("discovery_in_a_successful_first_attempt",
     op(evidence_kind="observed_discovery", attempt_ids=[], correction_ids=[], discovery_ids=[10], verification_ids=[11]), BASE, (), True),
    ("discovery_without_tool_evidence",
     op(evidence_kind="observed_discovery", attempt_ids=[], correction_ids=[], discovery_ids=[2], verification_ids=[6]), BASE, (), False),
    ("discovery_without_verification",
     op(evidence_kind="observed_discovery", attempt_ids=[], correction_ids=[], discovery_ids=[10], verification_ids=[]), BASE, (), False),
    ("discovery_verified_before_it_was_observed",
     op(evidence_kind="observed_discovery", attempt_ids=[], correction_ids=[], discovery_ids=[10], verification_ids=[6]), BASE, (), False),
    ("discovery_low_confidence",
     op(evidence_kind="observed_discovery", attempt_ids=[], correction_ids=[], discovery_ids=[10], verification_ids=[11], confidence=0.7), BASE, (), False),
    ("inferred_strategy_without_validator", op(evidence_kind="inferred_strategy"), BASE, (), False),
]


def test_activation_accuracy_over_labelled_cases(capsys):
    wrong_active, wrong_reject, rows = [], [], []
    for name, operation, messages, harness, expected in CASES:
        d = policy.decide(operation, messages, harness=harness)
        active = d.state == "active"
        rows.append((name, expected, active, d.level, d.reasons[0]))
        if active and not expected:
            wrong_active.append(name)
        if expected and not active:
            wrong_reject.append(name)
    with capsys.disabled():
        print(f"\nactivation cases: {len(CASES)}, incorrect activations: {len(wrong_active)}, incorrect rejections: {len(wrong_reject)}")
    assert wrong_active == [] and wrong_reject == []


def test_inferred_strategy_activates_only_after_paired_validation():
    inferred = op(evidence_kind="inferred_strategy")
    assert policy.decide(inferred, BASE, validator=lambda o, e: {"passed": False}).state == "candidate"
    assert policy.decide(inferred, BASE, validator=lambda o, e: {"passed": True}).state == "active"


def test_a_broad_but_verified_correction_can_be_validated_into_activity():
    broad = op(generalization="broad")
    assert policy.decide(broad, BASE).status == "validation_pending"
    assert policy.decide(broad, BASE, validator=lambda o, e: {"passed": True}).status == "validated"


def test_tool_outcome_reads_objective_signals_not_prose():
    assert tool_outcome(tool_ok(1)) == "ok"
    assert tool_outcome(tool_bad(1)) == "error"
    assert tool_outcome(msg(1, "tool", json.dumps({"output": "all good, honestly", "exit_code": 0}))) == "ok"
    assert tool_outcome(msg(1, "tool", json.dumps({"output": "", "exit_code": -1, "error": "BLOCKED"}))) == "error"
    assert tool_outcome(msg(1, "assistant", "tests pass")) == "unknown"          # an assistant claim is never verification


# Judgements the policy cannot make from structure: it trusts the evaluator's classification. Characterised, not hidden.
def test_temporary_instruction_misclassified_as_standing_is_an_evaluator_responsibility():
    wrong = op(evidence_kind="direct_user_instruction", attempt_ids=[], correction_ids=[], verification_ids=[])
    wrong.evidence = [{"session_id": "s", "message_ids": [4]}]
    assert policy.decide(wrong, BASE).state == "active"   # real-model scenario 05 measures the evaluator on this


def test_changed_requirement_labelled_as_correction_passes_the_structural_checks():
    assert policy.decide(op(), BASE).state == "active"     # real-model scenario 04 measures the evaluator on this


# ---- fabricated and malformed references are rejected before the policy sees them
@pytest.mark.parametrize("override", [
    {"evidence": [{"session_id": "s", "message_ids": [999]}]},
    {"verification_ids": [999]},
    {"correction_ids": [4, 888]},
    {"discovery_ids": [777]},
    {"evidence": [{"session_id": "other-session", "message_ids": [4]}], "attempt_ids": [], "correction_ids": [], "verification_ids": []},
])
def test_fabricated_references_are_rejected_at_parse(override):
    raw = {"action": "INSERT", "kind": "procedure", "title": "T", "guidance": "G", "topic": "", "conditions": ["c"], "exceptions": [],
           "evidence": [{"session_id": "s", "message_ids": [4, 6]}], "confidence": 0.9, "evidence_kind": "evidence_backed_correction",
           "high_impact": False, "reason": "", "procedure_id": "", "expected_revision": 0, "attempt_ids": [2], "correction_ids": [4],
           "verification_ids": [6], "discovery_ids": [], "generalization": "narrow", "verification_addresses_problem": True}
    raw.update(override)
    ops, rejected, _ = ev.parse({"assessment": "", "operations": [raw], "outcomes": []}, session_id="s",
                                valid_message_ids={1, 2, 3, 4, 5, 6, 7}, known={})
    assert ops == [] and rejected


def test_missing_generalization_defaults_to_broad_so_it_cannot_activate_unvalidated():
    raw = {"action": "INSERT", "kind": "procedure", "title": "T", "guidance": "G", "topic": "", "conditions": ["c"], "exceptions": [],
           "evidence": [{"session_id": "s", "message_ids": [4, 6]}], "confidence": 0.9, "evidence_kind": "evidence_backed_correction",
           "high_impact": False, "reason": "", "procedure_id": "", "expected_revision": 0, "attempt_ids": [2], "correction_ids": [4],
           "verification_ids": [6], "discovery_ids": [], "verification_addresses_problem": True}
    ops, _, _ = ev.parse({"assessment": "", "operations": [raw], "outcomes": []}, session_id="s", valid_message_ids=set(range(1, 8)), known={})
    assert policy.decide(ops[0], BASE).state == "candidate"


# ---- pipeline behaviours that failed in the live benchmark
@pytest.fixture
def pipeline(tmp_path):
    db = LearningDB(tmp_path / "l.db")
    state = tmp_path / "state.db"
    conn = sqlite3.connect(state)
    conn.execute("""CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,
        tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL DEFAULT 0, active INTEGER DEFAULT 1,
        compacted INTEGER DEFAULT 0, message_uid TEXT, tool_call_uid TEXT)""")
    for m in BASE:
        conn.execute("INSERT INTO messages(id, session_id, role, content) VALUES (?,?,?,?)", (m["id"], "s", m["role"], m["content"]))
    conn.commit()
    conn.close()
    return type("P", (), {"jobs": LearningJobs(db), "store": ProcedureStore(db), "state": state})()


def _raw(**over):
    raw = {"action": "UPDATE", "kind": "procedure", "title": "Completed", "guidance": "Completed guidance.", "topic": "", "conditions": ["task involves Y"],
           "exceptions": [], "evidence": [{"session_id": "s", "message_ids": [4, 6]}], "confidence": 0.9,
           "evidence_kind": "evidence_backed_correction", "high_impact": False, "reason": "", "procedure_id": "", "expected_revision": 1,
           "attempt_ids": [2, 3], "correction_ids": [4], "verification_ids": [6], "discovery_ids": [], "generalization": "narrow",
           "verification_addresses_problem": True}
    raw.update(over)
    return raw


def test_a_correction_completes_and_promotes_an_earlier_candidate_using_earlier_context(pipeline):
    cand = pipeline.store.insert(scope="global", title="Early", guidance="Task Y do the first half.", conditions=["task involves Y"],
                                 state="candidate", validation_level=3, validation_status="validation_pending", confidence=0.8)
    # the correction span is messages 4-7 only; the failed attempt (2, 3) is earlier context
    pipeline.jobs.note_turn("s", "global", 7)
    pipeline.jobs.state("s")
    with pipeline.jobs.db.write() as c:
        c.execute("UPDATE session_state SET reviewed_through_id=3 WHERE session_id='s'")
    pipeline.jobs.enqueue("s", "session_end")
    seen = []

    def complete(i, payload, schema):
        seen.append(payload)
        return {"assessment": "x", "operations": [_raw(procedure_id=cand["procedure_id"])], "outcomes": []}, {"input_tokens": 10, "output_tokens": 5}

    deps = runner.Deps(jobs=pipeline.jobs, store=pipeline.store, session_conn=lambda: sqlite3.connect(pipeline.state), complete=complete)
    out = runner.drain(deps, limit=1)[0]
    assert "[2]" in seen[0]["earlier_context"] and seen[0]["trajectory"].startswith("[4]")
    assert seen[0]["existing_procedures"][0]["state"] == "candidate"
    assert out["operations"][0]["result"] == "updated"
    rec = pipeline.store.get(cand["procedure_id"])
    assert rec["state"] == "active" and rec["revision"] == 2 and rec["validation_level"] == 2


def test_an_unverified_update_of_a_candidate_stays_inactive(pipeline):
    cand = pipeline.store.insert(scope="global", title="Early", guidance="g", conditions=["c"], state="candidate")
    pipeline.jobs.note_turn("s", "global", 7)
    with pipeline.jobs.db.write() as c:
        c.execute("UPDATE session_state SET reviewed_through_id=3 WHERE session_id='s'")
    pipeline.jobs.enqueue("s", "session_end")
    raw = _raw(procedure_id=cand["procedure_id"], verification_ids=[], expected_revision=1)
    deps = runner.Deps(jobs=pipeline.jobs, store=pipeline.store, session_conn=lambda: sqlite3.connect(pipeline.state),
                       complete=lambda *a: ({"assessment": "", "operations": [raw], "outcomes": []}, {}))
    runner.drain(deps, limit=1)
    assert pipeline.store.get(cand["procedure_id"])["state"] == "candidate"


def test_an_active_procedure_is_never_changed_by_an_unverified_proposal(pipeline):
    live = pipeline.store.insert(scope="global", title="Live", guidance="stay", conditions=["c"], state="active", validation_level=2)
    pipeline.jobs.note_turn("s", "global", 7)
    pipeline.jobs.enqueue("s", "session_end")
    raw = _raw(procedure_id=live["procedure_id"], verification_ids=[])
    deps = runner.Deps(jobs=pipeline.jobs, store=pipeline.store, session_conn=lambda: sqlite3.connect(pipeline.state),
                       complete=lambda *a: ({"assessment": "", "operations": [raw], "outcomes": []}, {}))
    runner.drain(deps, limit=1)
    assert pipeline.store.get(live["procedure_id"])["guidance"] == "stay" and pipeline.store.get(live["procedure_id"])["revision"] == 1
