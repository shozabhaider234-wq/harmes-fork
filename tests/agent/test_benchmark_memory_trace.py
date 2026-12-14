import json
from pathlib import Path
import sys

from benchmarks.core_profile_vs_on_demand.memory_tool_trace import (
    MemoryToolTrace,
    correlate_memory_tool_usage,
    safe_query_metadata,
)


def test_memory_trace_records_safe_query_and_result_metadata(tmp_path):
    path = tmp_path / "memory-tool-trace.jsonl"
    tracer = MemoryToolTrace(path, run_id="run-1", question_id="Q-1", architecture="B")
    tracer.provider_call_index = 3
    event, token = tracer.start(
        "memd_memory",
        "recall",
        "Rust memd",
        args={"action": "recall", "query": "  latest   release "},
        request_metadata={
            "instructions_characters": 1200,
            "instructions_sha256": "abc",
        },
        snapshot_hash="snapshot-hash",
        expected_fact_present=False,
    )
    tracer.set_records_retrieved(2)
    tracer.set_result("Synthetic private memory text", ["memory-1", "memory-2"])
    tracer.finish(event, token)

    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["run_id"] == "run-1" and row["question_id"] == "Q-1"
    assert row["architecture"] == "B" and row["provider_call_index"] == 3
    assert row["query_present"] is True and row["query_characters"] == len(
        "  latest   release "
    )
    assert (
        row["query_fingerprint"]
        == safe_query_metadata({"query": "latest release"}, "run-1")[
            "query_fingerprint"
        ]
    )
    assert row["retrieved_memory_ids"] == ["memory-1", "memory-2"]
    assert row["records_retrieved"] == 2 and row["result_characters"] == len(
        "Synthetic private memory text"
    )
    assert isinstance(row["result_token_estimate"], int)
    assert row["snapshot_hash"] == "snapshot-hash"
    assert row["expected_fact_present_in_snapshot"] is False
    assert row["instruction_characters"] == 1200 and row["instruction_sha256"] == "abc"
    assert "query_text" not in row
    assert "Synthetic private memory text" not in path.read_text(encoding="utf-8")


def test_raw_query_text_is_explicit_opt_in_for_synthetic_fixture(tmp_path):
    path = tmp_path / "trace.jsonl"
    tracer = MemoryToolTrace(
        path, run_id="run", question_id="Q", architecture="B", include_query_text=True
    )
    event, token = tracer.start(
        "memd_memory", "recall", "Rust memd", args={"query": "synthetic fixture query"}
    )
    tracer.finish(event, token)
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["query_text"] == "synthetic fixture query"


def test_memory_query_fingerprint_is_run_scoped_and_whitespace_stable():
    query = {"query": "  Active   project decision "}
    first = safe_query_metadata(query, "run-a")["query_fingerprint"]
    normalized = safe_query_metadata({"query": "active project decision"}, "run-a")[
        "query_fingerprint"
    ]
    other_run = safe_query_metadata(query, "run-b")["query_fingerprint"]
    assert first == normalized
    assert first != other_run


def test_memory_trace_correlates_request_and_following_provider_receipts():
    rows = [
        {
            "call_sequence": 4,
            "normalized": {
                "provider_total_input_tokens": 100,
                "cached_input_tokens": 60,
                "output_tokens": 12,
                "provider_total_tokens": 112,
            },
        },
        {
            "call_sequence": 5,
            "normalized": {
                "provider_total_input_tokens": 130,
                "cached_input_tokens": 70,
                "output_tokens": 8,
                "provider_total_tokens": 138,
            },
        },
    ]
    event = {"provider_call_index": 4}
    result = correlate_memory_tool_usage([event], {"per_call_usage": rows})[0]
    assert (
        result["continuation_call_index"] == 5
        and result["continuation_followed"] is True
    )
    assert result["request_provider_usage"]["input_tokens"] == 100
    assert result["request_provider_usage"]["cached_input_tokens"] == 60
    assert result["continuation_provider_usage"]["total_tokens"] == 138


def test_snapshot_identity_is_available_before_tool_trace_without_logging_snapshot_text():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks" / "hermes_vs_memd"))
    from benchmarks.hermes_vs_memd.pilot_agent_worker import compact_snapshot_metadata

    class SessionDB:
        def get_initial_context_snapshot(self, session_id):
            assert session_id == "child-session"
            return {
                "snapshot_hash": "snapshot-123", "lineage_id": session_id,
                "token_count": 17, "token_budget": 800,
                "selected_memory_ids": ["memory-1"],
                "context_text": "Private fixture fact: HNSW",
            }

    metadata = compact_snapshot_metadata(SessionDB(), "child-session", "HNSW")

    assert metadata == {
        "snapshot_hash": "snapshot-123", "lineage_id": "child-session",
        "token_count": 17, "token_budget": 800,
        "selected_memory_ids": ["memory-1"], "expected_fact_present": True,
    }
    assert "context_text" not in metadata
    assert "Private fixture fact" not in json.dumps(metadata)


def test_worker_attempt_artifacts_are_unique_and_retained_on_failure(
    tmp_path, monkeypatch
):
    sys.path.insert(
        0, str(Path(__file__).resolve().parents[2] / "benchmarks" / "hermes_vs_memd")
    )
    from benchmarks.hermes_vs_memd import run_pilot_live

    monkeypatch.setattr(
        run_pilot_live, "get_hermes_home", lambda: tmp_path / "credentials"
    )
    monkeypatch.setattr(run_pilot_live, "daemon_for", lambda _home: None)

    def fail_before_worker(*_args, **_kwargs):
        raise TimeoutError("synthetic private exception detail")

    monkeypatch.setattr(run_pilot_live, "run_measured_worker", fail_before_worker)
    task = {"id": "question-1", "question": "Synthetic question?", "answer": "answer"}
    first = run_pilot_live.run_one(
        "A", task, tmp_path / "home", tmp_path / "out", 1, False
    )
    second = run_pilot_live.run_one(
        "A", task, tmp_path / "home", tmp_path / "out", 1, False
    )

    assert first["worker_artifact_dir"] != second["worker_artifact_dir"]
    for result in (first, second):
        artifact_dir = tmp_path / "out" / Path(result["worker_artifact_dir"]).name
        assert (artifact_dir / "failure.json").is_file()
        assert (artifact_dir / "result.json").is_file()
        assert (artifact_dir / "receipt.json").is_file()
        failure = (artifact_dir / "failure.json").read_text(encoding="utf-8")
        assert "TimeoutError" in failure
        assert "synthetic private exception detail" not in failure


def test_question_timeout_persists_failure_and_unknown_usage_without_provider_calls(
    tmp_path, monkeypatch
):
    sys.path.insert(
        0, str(Path(__file__).resolve().parents[2] / "benchmarks" / "hermes_vs_memd")
    )
    from benchmarks.hermes_vs_memd import run_pilot_live

    monkeypatch.setattr(run_pilot_live, "get_hermes_home", lambda: tmp_path / "credentials")

    def timeout_worker(*_args, **kwargs):
        measurement = {
            "worker_exit_code": 1, "timed_out": True, "measurement_complete": False,
            "end_to_end_ms": 251, "usage_status": "unknown_timeout",
        }
        Path(kwargs["measurement_file"]).write_text(json.dumps(measurement), encoding="utf-8")
        return measurement

    monkeypatch.setattr(run_pilot_live, "run_measured_worker", timeout_worker)
    result = run_pilot_live.run_one(
        "A", {"id": "timeout-question", "question": "Synthetic?", "answer": "yes"},
        tmp_path / "home", tmp_path / "out", 1, False, timeout_seconds=0.25,
    )
    artifact_dir = Path(result["worker_artifact_dir"])

    assert result["completed"] is None
    assert result["failure_stage"] == "question_timeout"
    assert result["usage_status"] == "unknown_timeout"
    assert result["usage"].get("total_tokens") is None
    assert json.loads((artifact_dir / "diagnostic.json").read_text(encoding="utf-8"))[
        "worker_diagnostic_available"
    ] is False
    assert json.loads((artifact_dir / "failure.json").read_text(encoding="utf-8"))[
        "usage_status"
    ] == "unknown_timeout"
