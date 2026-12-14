"""The learning pre-gate skips single-turn sessions whose structural record shows nothing to learn from, and keeps the rest."""
import json

import pytest

from memd.clients.python.learning_runner import worth_evaluating

U, A, T = {"role": "user"}, {"role": "assistant"}, {"role": "tool"}


def exp(**signals):
    return {"signals": json.dumps(signals)}


def gate(messages, triggers, experiences, **kw):
    return worth_evaluating(messages, triggers, experiences, single_turn_signal_gate=True, **kw)


def test_event_triggers_and_multi_turn_sessions_always_pass():
    assert gate([U, A], ["verified_failure"], [exp()])
    assert gate([U, A, U, A], ["session_end"], [exp(tool_calls=0)])


def test_plain_conversation_without_tools_still_costs_nothing():
    assert not gate([U, A], ["session_end"], [exp()])


@pytest.mark.parametrize("signals", [
    {"tool_calls": 1, "tool_failures": 1}, {"tool_calls": 1, "verification_failed": True}, {"tool_calls": 1, "previous_turn_failed": True},
    {"tool_calls": 1, "user_followup": True}, {"tool_calls": 4}])
def test_single_turn_with_something_to_learn_from_is_evaluated(signals):
    assert gate([U, T, A], ["session_end"], [exp(**signals)])


def test_single_turn_whose_tool_use_was_clean_and_short_is_skipped():
    clean = exp(tool_calls=1, tool_failures=0, user_followup=False, verification_failed=False, previous_turn_failed=False)
    assert not gate([U, T, A], ["session_end"], [clean])
    assert worth_evaluating([U, T, A], ["session_end"], [clean])        # the earlier rule (gate off) still evaluates it


def test_a_session_without_a_record_keeps_the_earlier_rule():
    assert gate([U, T, A], ["session_end"], [])
    assert gate([U, T, A], ["session_end"], [exp()])                     # an empty signal record is unknown, not clean


def test_replay_of_the_eight_evaluated_sessions_of_a_real_ingestion_keeps_the_only_one_that_produced_a_procedure():
    """Signals of the 17-session H3 ingestion (tools, failures): 8 sessions reached the evaluator, 1 produced a procedure."""
    sessions = [dict(tool_calls=1, tool_failures=0), dict(tool_calls=1, tool_failures=0), dict(tool_calls=1, tool_failures=1),
                dict(tool_calls=1, tool_failures=1), dict(tool_calls=1, tool_failures=0), dict(tool_calls=1, tool_failures=0),
                dict(tool_calls=1, tool_failures=1), dict(tool_calls=2, tool_failures=1)]   # the last one made the procedure
    kept = [gate([U, T, A], ["session_end"], [exp(**s, user_followup=False, verification_failed=False, previous_turn_failed=False)]) for s in sessions]
    assert kept == [False, False, True, True, False, False, True, True] and kept[-1]
