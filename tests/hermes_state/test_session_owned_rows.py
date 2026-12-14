"""Every path that copies a session between stores carries all the rows the session owns.

"Owns" is read from the schema's foreign keys, so these contracts cover tables added later.
"""
from __future__ import annotations

import json

import pytest

from hermes_state import SessionDB
from hermes_state_session_graph import core_schema_dependents, export_dependents, session_dependents

SID = "owner"


@pytest.fixture
def stores(tmp_path):
    source, target = SessionDB(tmp_path / "source.db"), SessionDB(tmp_path / "target.db")
    _seed(source)
    yield source, target
    source.close()
    target.close()


def _seed(db: SessionDB) -> None:
    """One row in every session-owned table; the assert fails when a new one is not seeded here."""
    db.create_session(SID, "telegram", system_prompt="sys")
    db.append_message(SID, "user", "hello")
    db.store_initial_context_snapshot(SID, {
        "lineage_id": SID, "context_text": "remembered", "snapshot_version": 1, "snapshot_hash": "h",
        "created_at": 1.0, "token_count": 1, "token_budget": 10, "selected_memory_ids": ["m1"],
        "generation_method": "test", "configuration_version": "v1"})
    db.store_initial_context_diagnostics(SID, {
        "token_count_method": "test", "selected_memory_count": 1, "truncated": False, "budget_respected": True})
    assert db.begin_compaction_memory_extraction(f"compression:{SID}", SID)
    db._write_sql(
        "INSERT INTO session_model_usage (session_id, model, input_tokens) VALUES (?, 'm', 7)", (SID,))
    db.apply_telegram_topic_migration()
    db.bind_telegram_topic(chat_id="1", thread_id="2", user_id="1", session_key="agent:main:telegram:dm:1",
                           session_id=SID)
    assert set(_owned(db)) == {edge.table for edge in db._read_retrying_ioerr(session_dependents)}


def _owned(db: SessionDB, session_id: str = SID) -> dict:
    return db._read_retrying_ioerr(lambda conn: export_dependents(conn, [session_id]))[session_id]


def _comparable(rows_by_table: dict) -> dict:
    """Row content without the per-store ids a copy reassigns."""
    return {table: [{k: v for k, v in row.items() if k not in ("id", "display_order")} for row in rows]
            for table, rows in rows_by_table.items()}


def _move(source: SessionDB, target: SessionDB) -> dict:
    from hermes_cli.sessions_repair_profiles import Store, _MoveBatch

    class _Open:
        def db(self, store):
            return {"a": source, "b": target}[store.profile]

    batch = _MoveBatch(Store("a", None), Store("b", None))
    batch.fix_for(SID)
    result = batch.run(_Open())
    assert not batch._errors, batch._errors
    return result[SID]


def test_profile_move_carries_every_session_owned_row(stores):
    source, target = stores
    before = _comparable(_owned(source))
    assert _move(source, target)["moved"] == 1
    assert _comparable(_owned(target)) == before
    assert source.get_session(SID) is None and _owned(source) == {}


def test_profile_move_keeps_the_source_when_the_target_refuses_a_row(stores):
    """The target already holds the extraction claim under another session: nothing may be deleted."""
    source, target = stores
    before = _owned(source)
    target.create_session("other", "cli")
    assert target.begin_compaction_memory_extraction(f"compression:{SID}", "other")
    assert "moved" not in _move(source, target)
    assert _owned(source) == before
    assert target.get_compaction_memory_extraction(f"compression:{SID}")["session_id"] == "other"


def test_profile_move_keeps_a_source_holding_turns_the_target_lacks(stores):
    """Crash between copy and delete, then both copies got a turn: equal counts, different rows."""
    source, target = stores
    target.import_moved_session(source.export_session_for_move(SID), profile_name="b")
    source.append_message(SID, "user", "only in the source")
    target.append_message(SID, "user", "only in the target")
    before = _owned(source)
    assert "moved" not in _move(source, target)
    assert _owned(source) == before


def test_profile_move_settles_a_duplicate_despite_new_ids_and_another_saved_snapshot(stores):
    """Snapshots are write-once, so the target's own is accepted; reassigned row ids are not content."""
    source, target = stores
    target.create_session("resident", "cli")
    target.append_message("resident", "user", "takes the first row id")
    payload = source.export_session_for_move(SID)
    payload["dependents"].pop("initial_context_snapshot_diagnostics")
    snapshot = payload["dependents"].pop("initial_context_snapshots")[0]
    target.import_moved_session(payload, profile_name="b")
    target.store_initial_context_snapshot(SID, {
        **snapshot, "context_text": "the target's own", "snapshot_hash": "other", "selected_memory_ids": []})
    target.append_message(SID, "assistant", "later turn in the target")
    assert _move(source, target)["moved"] == 1
    assert source.get_session(SID) is None


def test_export_import_round_trips_session_history_rows(stores):
    source, target = stores
    history = {edge.table for edge in core_schema_dependents()} - {"messages"}
    for payload in (source.export_session(SID), source.export_all(include_inactive=True)[0]):
        assert set(payload["dependents"]) == history
    assert target.import_sessions([json.loads(json.dumps(payload))])["ok"]
    expected = {t: rows for t, rows in _owned(source).items() if t in history}
    assert {t: rows for t, rows in _owned(target).items() if t in history} == expected


def test_import_cannot_write_outside_the_imported_session(stores):
    source, target = stores
    target.create_session("victim", "cli")
    payload = source.export_session(SID)
    rows = payload["dependents"]
    for row in rows["compaction_memory_extractions"] + rows["initial_context_snapshots"]:
        row.update({"session_id": "victim", 'nope") VALUES (1); --': 1})
    rows["initial_context_snapshot_diagnostics"][0]["session_id"] = "victim"
    rows['sessions"; DROP TABLE sessions; --'] = [{"id": "x"}]
    rows["messages"] = [{"session_id": "victim", "role": "user", "timestamp": 1.0}]
    rows["sessions"] = [{"id": "smuggled", "source": "cli", "started_at": 1.0}]

    assert target.import_sessions([payload])["ok"]
    assert _owned(target, "victim") == {}
    assert target.get_session("smuggled") is None
    assert target.get_initial_context_snapshot(SID)["context_text"] == "remembered"
    bad = {**payload, "id": "bad", "dependents": {"session_model_usage": [{"model": ["nested"]}]}}
    assert not target.import_sessions([bad])["ok"]


def test_recovery_copies_every_session_owned_row(tmp_path):
    from hermes_cli.session_recovery import recover_session_database

    source_path, output = tmp_path / "damaged.db", tmp_path / "recovered.db"
    db = SessionDB(source_path)
    _seed(db)
    before = _owned(db)
    db.close()
    report = recover_session_database(source_path, output, work_dir=tmp_path)
    assert report["complete"] and report["verified"], report["verification"]
    recovered = SessionDB(output)
    try:
        assert _owned(recovered) == before
    finally:
        recovered.close()
