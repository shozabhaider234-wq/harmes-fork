"""memory.review_statements: broad sends third-person state changes to the review and counts only memory WRITES as 'saved'."""
import json

import pytest

from agent.review_selector import is_statement, unsaved_statements

UPDATES = ["From now on, EU customers get 14 days of retention under the new privacy rule; every other customer stays where it was.",
           "Maya Idris has taken over report-exporter from Hana Sato as of this week, so Maya Idris is the owner now.",
           "Update: the report-exporter request timeout is 898 ms now, the old value was too tight.",
           "Small change for ledger-worker: the gateway keeps its hostname but now listens on port 4868."]


@pytest.mark.parametrize("text", UPDATES)
def test_third_person_updates_reach_the_review_only_in_broad_mode(text):
    assert not is_statement(text) and is_statement(text, broad=True)


@pytest.mark.parametrize("text", ["Can you tell me why our nightly export keeps failing?", "Write a summary of the dump.", "Thanks!", "ok",
                                  "What is the retention for EU customers?", "Please remember to rotate the key."])
def test_questions_requests_and_chatter_stay_out_in_both_modes(text):
    assert not is_statement(text) and not is_statement(text, broad=True)


def _turn(user, *calls):
    msgs = [{"role": "user", "content": user}]
    if calls:
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "memd_memory", "arguments": json.dumps({"action": a})}} for a in calls]})
    return msgs


def test_a_read_only_memory_call_does_not_count_as_having_saved_in_broad_mode():
    messages = _turn("We have moved the orders client to the v3 endpoint.", "recall", "history") + [{"role": "assistant", "content": "ok"}]
    assert unsaved_statements(messages) == []                       # earlier rule: any memd_memory call = saved
    assert unsaved_statements(messages, broad=True) == ["We have moved the orders client to the v3 endpoint."]


def test_a_memory_write_still_counts_as_saved_in_broad_mode():
    messages = _turn("We have moved the orders client to the v3 endpoint.", "remember") + [{"role": "assistant", "content": "ok"}]
    assert unsaved_statements(messages, broad=True) == []
