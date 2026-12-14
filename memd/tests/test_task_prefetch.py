"""Experimental task prefetch: matching memories ride with a message once, and only when switched on."""
import memd.clients.python.hermes_bridge as bridge
from memd.tests.test_profile_storage import _Daemon, _record


def test_matching_memories_arrive_once_and_only_when_enabled(tmp_path):
    daemon = _Daemon(tmp_path / "memories.db")
    home = tmp_path / ".hermes"
    home.mkdir()
    endpoint = f"tcp:127.0.0.1:{daemon.address[1]}"
    try:
        scope = bridge.MemdMemoryProvider._scope(home, {})
        with daemon.client() as client:
            for record in (
                    _record(scope, "event", "export job failed on Tuesday", kind="episodic"),
                    _record(scope, "secret", "export job password is hunter2", tags=["secret"]),
                    _record(scope, "stale", "export job failed on Monday", expires_at="2020-01-01T00:00:00Z"),
                    _record(scope, "far", "completely unrelated gardening note")):
                client.store(record)

        def provider(task_prefetch, context="primary"):
            made = bridge.MemdMemoryProvider({"endpoint": endpoint, "task_prefetch": task_prefetch})
            made.initialize("s", hermes_home=str(home), agent_context=context)
            return made

        question = "why did the export job fail on Tuesday"
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
        token = set_hermes_home_override(home)
        try:
            assert provider(False).prefetch(question) == ""
            assert provider(True, "subagent").prefetch(question) == ""
            on = provider({"max_distance": 0.6})
            first = on.prefetch(question)
            assert "export job failed on Tuesday" in first
            assert "hunter2" not in first and "Monday" not in first and "gardening" not in first
            assert on.prefetch(question) == ""  # already in the conversation
            on.on_pre_compress([])
            assert on.prefetch(question) == first  # compression may have dropped it
        finally:
            reset_hermes_home_override(token)
    finally:
        daemon.stop()


def test_a_resumed_session_does_not_attach_what_its_conversation_still_holds(tmp_path):
    """The record of what was attached must survive the process: it is the conversation itself."""
    import sqlite3
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override

    daemon = _Daemon(tmp_path / "memories.db")
    home = tmp_path / ".hermes"
    home.mkdir()
    state = sqlite3.connect(home / "state.db")
    state.execute("CREATE TABLE messages(session_id TEXT, content TEXT, api_content TEXT, active INTEGER)")
    state.commit()
    token = set_hermes_home_override(home)
    try:
        scope = bridge.MemdMemoryProvider._scope(home, {})
        with daemon.client() as client:
            client.store(_record(scope, "event", "export job failed on Tuesday", kind="episodic"))

        def resumed():  # a new process each time
            made = bridge.MemdMemoryProvider(
                {"endpoint": f"tcp:127.0.0.1:{daemon.address[1]}", "task_prefetch": {"max_distance": 0.6}})
            made.initialize("s", hermes_home=str(home))
            return made

        question = "why did the export job fail on Tuesday"
        first = resumed().prefetch(question)
        assert "export job failed on Tuesday" in first
        state.execute("INSERT INTO messages VALUES('s', ?, ?, 1)", (question, question + "\n\n" + first))
        state.execute("INSERT INTO messages VALUES('other', 'export job failed on Tuesday', NULL, 1)")
        state.commit()
        assert resumed().prefetch(question) == ""
        # A search result already in context counts as well; rewound or compacted rows do not.
        state.execute("UPDATE messages SET api_content=NULL, content=? WHERE session_id='s'",
                      ('{"summary": "export job failed on Tuesday"}',))
        state.commit()
        assert resumed().prefetch(question) == ""
        state.execute("UPDATE messages SET active=0 WHERE session_id='s'")
        state.commit()
        assert resumed().prefetch(question) == first
    finally:
        state.close()
        reset_hermes_home_override(token)
        daemon.stop()


import pytest as _pytest


@_pytest.mark.parametrize("message", [
    "How many hours did Priya log on Beacon? Use only what I've told you in our earlier conversations.",
    "What did we decide about the deploy window?", "Remember when I said the staging port changed?",
    "As we agreed last time, which team owns auth-api?", "From everything I've told you, who reviews infra changes?",
    "What was in our previous session about the migration?", "I told you the account name already."])
def test_messages_that_depend_on_earlier_conversations_get_the_search_note(message):
    from memd.clients.python.task_prefetch import EARLIER_NOTE, earlier_conversation_note
    assert earlier_conversation_note(message) == EARLIER_NOTE


@_pytest.mark.parametrize("message", [
    "What is 25 \u00d7 16?", "Explain binary search.", "What's the capital of France?", "Which git branch am I on right now?",
    "Rename this function and run the tests before committing.", "Summarize README.md", "Write a script that sorts the file", ""])
def test_unrelated_messages_cost_nothing(message):
    from memd.clients.python.task_prefetch import earlier_conversation_note
    assert earlier_conversation_note(message) == ""


def test_the_search_note_can_skip_plain_statements_and_keeps_questions_and_requests():
    from memd.clients.python.task_prefetch import EARLIER_NOTE, earlier_conversation_note
    statement = "Finance also signed off $500 for team training in Q3, on top of the other Q3 lines we've discussed. That's all for now."
    assert earlier_conversation_note(statement) == EARLIER_NOTE                       # default: unchanged
    assert earlier_conversation_note(statement, asks_only=True) == ""                 # statement: the review records it, no lookup
    for asked in ("How much of the Q3 budget is left, from what I've told you?",
                  "Same rule for the release code as we agreed earlier. Just give me the code.",
                  "Use only what I've told you in our earlier conversations. Give a single integer."):
        assert earlier_conversation_note(asked, asks_only=True) == EARLIER_NOTE


@_pytest.mark.parametrize("text,expected", [
    ("please remember that the orders client calls /v3/orders", True), ("For scripts connect as ingest; please keep that in mind.", True),
    ("Forget the old rota.", True), ("make a note of the new port", True), ("Update your memory: standup is at 9.", True),
    ("From now on, EU customers get 14 days of retention.", False), ("Dmitri has taken over audit-archive as of this week.", False),
    ("We also paid $8,500 to the vendor, charge it to the migration budget.", False), ("", False)])
def test_explicit_memory_requests_are_recognised(text, expected):
    from memd.clients.python.task_prefetch import explicit_memory_request
    assert explicit_memory_request(text) is expected
