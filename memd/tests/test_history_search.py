"""memd's ``history`` action searches real Hermes transcripts by keywords, not by exact phrase."""
import sqlite3

import pytest

from hermes_state import SessionDB
from memd.clients.python.hermes_bridge import MemdMemoryProvider


@pytest.fixture
def home(tmp_path):
    path = tmp_path / ".hermes"
    path.mkdir()
    return path


@pytest.fixture
def db(home):
    d = SessionDB(db_path=home / "state.db")
    yield d
    d.close()


def _provider(monkeypatch, home, session_id, **kwargs):
    provider = MemdMemoryProvider({"endpoint": "tcp:127.0.0.1:9"})
    monkeypatch.setattr(provider, "_ensure_daemon", lambda *_args: None)
    provider.initialize(session_id, hermes_home=str(home), **kwargs)
    return provider


def _set_flags(home, message_id, *, active, compacted):
    with sqlite3.connect(home / "state.db") as conn:
        conn.execute("UPDATE messages SET active=?, compacted=? WHERE id=?", (active, compacted, message_id))


def test_keywords_in_any_order_find_past_messages_the_model_cannot_already_see(monkeypatch, home, db):
    """The model sends keywords, not the transcript's wording. A hit must be a message the model
    cannot see now: not this chat's live turns, not undone turns, not tool output, not other
    sessions' hidden helpers."""
    for sid, source in (("past", "cli"), ("now", "cli"), ("helper", "subagent")):
        db.create_session(session_id=sid, source=source, model="m")
    db.append_message("past", role="user", content="Team decision: Project Northstar will use HNSW for the retrieval index.")
    undone = db.append_message("past", role="user", content="Undone idea: Northstar retrieval index HNSW is too slow.")
    db.append_message("past", role="tool", tool_name="memd_memory", content="recall result: Northstar HNSW retrieval index")
    db.append_message("helper", role="assistant", content="Helper note: Northstar HNSW retrieval index checked.")
    db.append_message("now", role="user", content="Is HNSW the retrieval index for Northstar?")
    left_context = db.append_message("now", role="user", content="Earlier in this chat: Northstar HNSW retrieval index needs 12 GB.")
    _set_flags(home, undone, active=0, compacted=0)
    _set_flags(home, left_context, active=0, compacted=1)

    hits = _provider(monkeypatch, home, "now").search_sessions("Northstar HNSW retrieval index")

    assert sorted((hit["session_id"], "decision" in hit["excerpt"] or "12 GB" in hit["excerpt"]) for hit in hits) == [
        ("now", True), ("past", True)]
    assert all({"session_id", "message_uid", "excerpt", "source_ref"} <= set(hit) for hit in hits)


def test_the_question_being_asked_does_not_hide_past_matches(monkeypatch, home, db):
    """The current question often holds every query word. If it counts as a match, the search never
    relaxes to partial matches, and dropping it afterwards leaves nothing."""
    for sid in ("past", "now"):
        db.create_session(session_id=sid, source="cli", model="m")
    db.append_message("past", role="user", content="For Meridian, Priya handles each release.")
    db.append_message("now", role="user", content="Search our past conversations: who is the release manager for Meridian?")

    hits = _provider(monkeypatch, home, "now").search_sessions("Meridian release manager")

    assert [hit["session_id"] for hit in hits] == ["past"]


def test_subagent_history_stays_in_its_parent_session_even_when_other_sessions_match_better(monkeypatch, home, db):
    for sid in ("parent", "other"):
        db.create_session(session_id=sid, source="cli", model="m")
    db.append_message("parent", role="user", content="Parent agreed on HNSW for the Northstar retrieval index.")
    for _ in range(120):
        db.append_message("other", role="user", content="HNSW retrieval index Northstar HNSW retrieval index HNSW")

    child = _provider(monkeypatch, home, "child", agent_context="subagent", parent_session_id="parent")
    hits = child.search_sessions("Northstar HNSW retrieval index")

    assert [hit["session_id"] for hit in hits] == ["parent"]
