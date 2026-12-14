"""Offline tests for benchmark checkpoint identity and lineage continuity."""

import copy

import pytest

from benchmarks.compact_initial_context.run_completion_benchmark import (
    _checkpoint_lineage_state,
    _restore_lineage_state,
)


def _lineage(tmp_path, *, phase="prepared", correction="before-correction"):
    home = tmp_path / "profile-B"
    (home / "memd").mkdir(parents=True)
    (home / "state.db").write_bytes(b"hermes-state")
    (home / "memd" / "memories.db").write_bytes(correction.encode())
    receipt = (
        {
            "parent_session_id": "parent-1",
            "child_session_id": "child-1",
            "child_snapshot": {
                "snapshot_hash": "snapshot-1",
                "context_text": "fixture evidence",
            },
        }
        if phase == "prepared"
        else {}
    )
    return {
        ("B", "correction_conflict"): {
            "home": home,
            "phase": phase,
            "parent_session_id": "parent-1",
            "session_id": "child-1" if phase == "prepared" else None,
            "receipt": receipt,
        }
    }


def test_uninterrupted_and_resumed_checkpoint_preserve_same_child_and_snapshot(
    tmp_path,
):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}
    live_state = _lineage(tmp_path)
    checkpoint = {"resume_state": _checkpoint_lineage_state(live_state, fixture_hashes)}

    restored = _restore_lineage_state(
        checkpoint, fixture_hashes, {"B:correction_conflict"}
    )

    assert restored[("B", "correction_conflict")]["session_id"] == "child-1"
    assert (
        restored[("B", "correction_conflict")]["receipt"]["child_snapshot"][
            "snapshot_hash"
        ]
        == "snapshot-1"
    )
    assert (
        restored[("B", "correction_conflict")]["home"]
        == live_state[("B", "correction_conflict")]["home"]
    )


@pytest.mark.parametrize("phase", ["seeded", "prepared"])
def test_resume_at_compaction_boundaries_keeps_or_reuses_checkpointed_state(
    tmp_path, phase
):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}
    state = _lineage(tmp_path, phase=phase)
    checkpoint = {"resume_state": _checkpoint_lineage_state(state, fixture_hashes)}

    restored = _restore_lineage_state(
        checkpoint, fixture_hashes, {"B:correction_conflict"}
    )

    resumed = restored[("B", "correction_conflict")]
    assert resumed["phase"] == phase
    assert (resumed.get("session_id") == "child-1") is (phase == "prepared")


def test_resume_after_correction_write_uses_updated_database_fingerprint(tmp_path):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}
    state = _lineage(tmp_path, correction="after-correction")
    checkpoint = {"resume_state": _checkpoint_lineage_state(state, fixture_hashes)}

    restored = _restore_lineage_state(
        checkpoint, fixture_hashes, {"B:correction_conflict"}
    )

    db = restored[("B", "correction_conflict")]["home"] / "memd" / "memories.db"
    assert db.read_bytes() == b"after-correction"


def test_resume_after_compaction_adopts_durable_receipt_without_creating_new_child(
    tmp_path,
):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}
    state = _lineage(tmp_path, phase="seeded")
    live = state[("B", "correction_conflict")]
    live.update({
        "phase": "compaction_in_progress",
        "lineage_output": str(tmp_path / "receipt.json"),
        "pre_compaction_database_identity": {
            "memd": {
                "path": str(live["home"] / "memd" / "memories.db"),
                "sha256": "before",
            }
        },
    })
    checkpoint = {"resume_state": _checkpoint_lineage_state(state, fixture_hashes)}
    receipt = {
        "parent_session_id": "parent-1",
        "child_session_id": "child-after-compaction",
        "lineage_rotated": True,
        "extraction_receipt": {"status": "complete"},
        "write_precedes_child_context": True,
        "child_snapshot": {
            "snapshot_hash": "snapshot-after",
            "context_text": "durable correction",
        },
    }
    (tmp_path / "receipt.json").write_text(
        __import__("json").dumps(receipt), encoding="utf-8"
    )
    (live["home"] / "memd" / "memories.db").write_bytes(b"database-after-compaction")

    restored = _restore_lineage_state(
        checkpoint, fixture_hashes, {"B:correction_conflict"}
    )

    resumed = restored[("B", "correction_conflict")]
    assert resumed["phase"] == "prepared"
    assert resumed["session_id"] == "child-after-compaction"
    assert resumed["receipt"]["child_snapshot"]["snapshot_hash"] == "snapshot-after"


def test_resume_rejects_unreceipted_database_change_during_compaction(tmp_path):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}
    state = _lineage(tmp_path, phase="seeded")
    live = state[("B", "correction_conflict")]
    live.update({
        "phase": "compaction_in_progress",
        "lineage_output": str(tmp_path / "missing.json"),
    })
    checkpoint = {"resume_state": _checkpoint_lineage_state(state, fixture_hashes)}
    (live["home"] / "memd" / "memories.db").write_bytes(b"partial-compaction")

    with pytest.raises(ValueError, match="changed during interrupted compaction"):
        _restore_lineage_state(checkpoint, fixture_hashes, {"B:correction_conflict"})


def test_resume_fails_explicitly_for_missing_database_or_changed_snapshot(tmp_path):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}
    state = _lineage(tmp_path)
    checkpoint = {"resume_state": _checkpoint_lineage_state(state, fixture_hashes)}
    saved = copy.deepcopy(checkpoint)
    db = state[("B", "correction_conflict")]["home"] / "state.db"
    db.unlink()

    with pytest.raises(ValueError, match="database is missing"):
        _restore_lineage_state(checkpoint, fixture_hashes, {"B:correction_conflict"})

    db.write_bytes(b"hermes-state")
    saved["resume_state"]["lineages"]["B:correction_conflict"]["snapshot_hash"] = (
        "wrong-snapshot"
    )
    with pytest.raises(ValueError, match="snapshot identity is inconsistent"):
        _restore_lineage_state(saved, fixture_hashes, {"B:correction_conflict"})


def test_resume_rejects_missing_or_inconsistent_lineage_metadata(tmp_path):
    fixture_hashes = {"A": "fixture-A", "B": "fixture-B"}

    with pytest.raises(ValueError, match="durable lineage state is missing"):
        _restore_lineage_state({}, fixture_hashes, {"B:correction_conflict"})

    state = _lineage(tmp_path)
    checkpoint = {"resume_state": _checkpoint_lineage_state(state, fixture_hashes)}
    checkpoint["resume_state"]["lineages"]["B:correction_conflict"][
        "fixture_sha256"
    ] = "stale-fixture"
    with pytest.raises(ValueError, match="fixture metadata is inconsistent"):
        _restore_lineage_state(checkpoint, fixture_hashes, {"B:correction_conflict"})
