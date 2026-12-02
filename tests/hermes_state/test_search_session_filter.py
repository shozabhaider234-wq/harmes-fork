"""``search_messages(session_id=...)`` limits every search route to one session, so a caller that must
stay inside one conversation (memd's subagent history) is not crowded out by better matches elsewhere."""

import pytest

from hermes_state import SessionDB


@pytest.fixture
def db(tmp_path):
    d = SessionDB(db_path=tmp_path / "state.db")
    for sid in ("s1", "s2"):
        d.create_session(session_id=sid, source="cli", model="m")
        d.append_message(sid, role="user", content="Sarah prefers the standup meeting scheduled early on Thursday mornings")
        d.append_message(sid, role="tool", tool_name="terminal", content="standup log line")
        d.append_message(sid, role="user", content="桂林漓江风景很美，值得一去")
    yield d
    d.close()


@pytest.mark.parametrize("query, kwargs, stale", [
    ("standup Thursday", {}, False),                                          # FTS match
    ("when does Sarah like her standup scheduled", {}, False),                # OR-relaxed retry
    ("standup", {"role_filter": ["tool"]}, False),                            # tool rows: LIKE scan
    ("桂林漓江风景", {}, False),                                               # CJK routes
    ("standup Thursday", {}, True),                                           # stale FTS: LIKE fallback
])
def test_session_filter_holds_on_every_route(db, query, kwargs, stale):
    if stale:
        db._fts_stale = True
    both = {row["session_id"] for row in db.search_messages(query, **kwargs)}
    only_s2 = {row["session_id"] for row in db.search_messages(query, session_id="s2", **kwargs)}
    not_live_s2 = {row["session_id"] for row in db.search_messages(query, exclude_live_session_id="s2", **kwargs)}

    assert both == {"s1", "s2"}
    assert only_s2 == {"s2"}
    assert not_live_s2 == {"s1"}
