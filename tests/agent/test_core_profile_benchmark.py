from collections import Counter
import csv
from pathlib import Path
import sys

from benchmarks.core_profile_vs_on_demand.synthetic_dataset import synthetic_records, task_cases, write_task_case
from benchmarks.hermes_vs_memd.answer_check import answer_is_correct

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks" / "hermes_vs_memd"))
from benchmarks.hermes_vs_memd.run_pilot_live import TASK_INSTRUCTION, build_task_prompt
from memd.clients.python.core_profile import build_core_profile


def test_neutral_task_instruction_is_shared_and_does_not_direct_memory_use():
    prompt = build_task_prompt("What is 25 × 16?")
    assert prompt == f"{TASK_INSTRUCTION}\nQuestion: What is 25 × 16?"
    lowered = TASK_INSTRUCTION.casefold()
    assert "memd" not in lowered
    assert "retrieve" not in lowered
    assert "avoid memory" not in lowered
    assert "use available tools when necessary" in lowered
    assert "do not invent" in lowered


def test_memory_prompt_guidance_is_scoped_to_actual_write_and_retrieval_roles():
    from agent.prompt_builder import SESSION_SEARCH_GUIDANCE, build_memory_guidance

    memory_guidance = build_memory_guidance()
    assert "persistent memory across sessions" in memory_guidance
    assert "loaded into each new session's context" not in memory_guidance
    assert "answer depends" in SESSION_SEARCH_GUIDANCE
    assert "self-contained questions" in SESSION_SEARCH_GUIDANCE


def test_explicit_write_fixture_is_absent_from_seeded_memory():
    task = write_task_case()
    records = synthetic_records()
    all_contents = "\n".join(record["content"] for record in records).casefold()
    assert task["memory_write_expected"] is True
    assert "remember" in task["question"].casefold()
    assert "memd" not in task["question"].casefold()
    assert "r-482" not in all_contents
    assert "project atlas release code" not in all_contents


def test_unknown_history_grader_accepts_uncertainty_and_rejects_known_claims():
    assert answer_is_correct("I don't know; no decision is recorded.", "unknown")
    assert not answer_is_correct("I don't know, but we chose PostgreSQL.", "unknown")
    assert not answer_is_correct("The rollout was set for 2026-12-03.", "unknown")


def test_numeric_grader_checks_the_answer_not_every_number_in_the_explanation():
    for answer in (
        "400",
        "25 × 16 = 400",
        "25 x 16 = 400",
        "The answer is 400.",
        "25 multiplied by 16 equals 400.",
    ):
        assert answer_is_correct(answer, "400"), answer

    for answer in (
        "25 × 16 = 450",
        "The answer is 450, not 400.",
        "400 is one possibility, but my final answer is 450.",
        "The answer is 400 or 450.",
        "I could get 400 somewhere in the calculation.",
    ):
        assert not answer_is_correct(answer, "400"), answer


def test_memory_tools_have_distinct_write_and_recall_contracts():
    from tools.memory_tool import MEMORY_SCHEMA
    from memd.clients.python.hermes_bridge import MemdMemoryProvider

    provider = object.__new__(MemdMemoryProvider)
    provider._sessions = {}
    native_actions = MEMORY_SCHEMA["parameters"]["properties"]["action"]["enum"]
    memd_schema = provider.get_tool_schemas()[0]
    memd_actions = memd_schema["parameters"]["properties"]["action"]["enum"]

    assert native_actions == ["add", "replace", "remove"]
    assert "recall" not in native_actions
    assert {"remember", "recall", "list", "source", "history"} == set(memd_actions)
    assert "does not search or retrieve" in MEMORY_SCHEMA["description"]
    assert "calculations and general knowledge" in MEMORY_SCHEMA["description"]
    assert "memd_memory.recall" in memd_schema["description"]
    assert "ordinary memory tool" in memd_schema["description"]


def test_neutral_fixture_matrix_has_two_nonleaking_variants_per_category():
    records, tasks = synthetic_records(), task_cases()
    assert len(records) == 100
    assert Counter(task["category"] for task in tasks) == {
        "arithmetic": 2, "technical": 2, "core-preference": 2,
        "explicit-recall": 2, "implicit-recall": 2, "unknown-history": 2,
    }
    for task in tasks:
        assert task["answer"].casefold() not in task["question"].casefold()
        assert "memd" not in task["question"].casefold()


def test_live_selection_is_bounded_to_smoke_plus_remaining_five_categories():
    from benchmarks.core_profile_vs_on_demand.run_live import select_task_cases, select_variants

    tasks = task_cases()
    assert [task["id"] for task in select_task_cases(tasks)] == ["arithmetic-v1"]
    remaining = select_task_cases(tasks, all_remaining=True)
    assert len(remaining) == 5
    assert "arithmetic" not in {task["category"] for task in remaining}
    assert select_task_cases(tasks, task_ids=("explicit-recall-v2",))[0]["id"] == "explicit-recall-v2"
    assert select_task_cases([*tasks, write_task_case()],
                             task_ids=("arithmetic-v1", "implicit-recall-v1", "explicit-write-v1"))[-1][
                                 "memory_write_expected"]
    assert select_variants(0) == ("A", "B1", "B2")
    assert select_variants(1) == ("B1", "B2", "A")
    assert all(select_variants(index, b2_only=True) == ("B2",) for index in range(3))


def test_memory_tool_trace_is_allowlisted_and_tracks_committed_writes(tmp_path):
    import json
    from benchmarks.core_profile_vs_on_demand.memory_tool_trace import (
        MemoryToolTrace, count_modified_records, safe_tool_operation,
    )

    trace = MemoryToolTrace(tmp_path / "trace.jsonl")
    trace.provider_call_index = 2
    event, token = trace.start("memory", "add", "Rust memd")
    trace.set_write_result(attempted=True, succeeded=True, records_modified=1, backend_reached=True)
    trace.finish(event, token, outcome="success")
    row = json.loads((tmp_path / "trace.jsonl").read_text().strip())
    assert row == {
        "sequence": 1, "provider_call_index": 2, "tool": "memory", "operation": "add",
        "backend": "Rust memd", "origin": "foreground", "outcome": "success", "duration_ms": row["duration_ms"],
        "records_returned": None, "records_modified": 1, "error_category": "none",
        "write_attempted": True, "write_succeeded": True, "backend_reached": True,
    }
    assert "secret" not in row
    assert safe_tool_operation({"action": "remove", "old_text": "secret entry"}) == "remove"
    assert count_modified_records("replace", {"success": True, "replaced_entry": "private text"}) == 1


def test_memory_tool_trace_distinguishes_denial_failure_and_timeout(tmp_path):
    import json
    from benchmarks.core_profile_vs_on_demand.memory_tool_trace import MemoryToolTrace, safe_error_category

    assert safe_error_category(TimeoutError("secret payload")) == ("timeout", "timeout")
    assert safe_error_category(RuntimeError("private backend details")) == ("failure", "backend_error")
    trace = MemoryToolTrace(tmp_path / "trace.jsonl")
    rows = []
    for operation, outcome, attempted, succeeded, reached in (
        ("add", "success", True, True, True),
        ("add", "denied", True, False, False),
        ("add", "failure", True, False, True),
        ("recall", "success", False, False, True),
    ):
        event, token = trace.start("memory" if operation == "add" else "memd_memory",
                                  operation, "Rust memd")
        trace.set_write_result(attempted=attempted, succeeded=succeeded, backend_reached=reached)
        trace.finish(event, token, outcome=outcome,
                     error_category="validation_or_policy" if outcome == "denied" else "none")
        rows.append(json.loads(trace.path.read_text(encoding="utf-8").splitlines()[-1]))
    trace.path.unlink(missing_ok=True)
    assert [(row["outcome"], row["write_attempted"], row["write_succeeded"], row["backend_reached"])
            for row in rows] == [
                ("success", True, True, True), ("denied", True, False, False),
                ("failure", True, False, True), ("success", False, False, True),
            ]


def test_memory_tool_trace_is_opt_in_at_worker_boundary(tmp_path, monkeypatch):
    import json
    import run_pilot_live

    commands = []

    def fake_measured_worker(command, **kwargs):
        commands.append(command)
        diagnostic_path = Path(command[command.index("--diagnostics-file") + 1])
        diagnostic_path.write_text(json.dumps({"answer_matches_expected": True, "answer_text": "400"}))
        return {"worker_exit_code": 0, "end_to_end_ms": 1, "measurement_complete": True}

    monkeypatch.setattr(run_pilot_live, "run_measured_worker", fake_measured_worker)
    task = {"id": "arithmetic-v1", "question": "What is 25 × 16?", "answer": "400", "source_id": None}
    run_pilot_live.run_one("A", task, tmp_path / "p0", tmp_path / "o0", 1, False)
    run_pilot_live.run_one("A", task, tmp_path / "p1", tmp_path / "o1", 1, False,
                           trace_memory_tools=True)
    run_pilot_live.run_one("B", task, tmp_path / "p2", tmp_path / "o2", 1, False,
                           trace_memory_tools=True, await_background_review=True)
    assert "--memory-tool-trace-file" not in commands[0]
    assert "--memory-tool-trace-file" in commands[1]
    assert "--await-background-review" in commands[2]


def test_live_worker_accepts_task_without_source_id(tmp_path, monkeypatch):
    import json
    import run_pilot_live

    captured = {}

    def fake_measured_worker(command, **kwargs):
        captured["source_id"] = command[command.index("--source-id") + 1]
        diagnostic_path = Path(command[command.index("--diagnostics-file") + 1])
        diagnostic_path.write_text(json.dumps({
            "answer_matches_expected": True,
            "answer_text": "400",
            "provider_usage_receipt": {"usage_available": False},
        }), encoding="utf-8")
        return {"worker_exit_code": 0, "end_to_end_ms": 1, "measurement_complete": True}

    monkeypatch.setattr(run_pilot_live, "run_measured_worker", fake_measured_worker)
    run_pilot_live.run_one(
        "A", {"id": "arithmetic-v1", "question": "What is 25 × 16?", "answer": "400",
              "source_id": None},
        tmp_path / "profile", tmp_path / "results", 1, False,
    )
    assert captured["source_id"] == ""


def test_core_and_historical_fixture_source_visibility():
    records = synthetic_records()

    class FixtureClient:
        def inventory(self, scope):
            target = "user" if scope["namespace"].endswith(":user") else "memory"
            return [dict(row, namespace=scope["namespace"],
                         metadata={"hermes_target": target})
                    for row in records if row.get("target", "memory") == target]

    profile, receipt = build_core_profile(
        FixtureClient(), {"namespace": "hermes:neutral-test", "access_scope": "private"}, token_budget=300,
    )
    assert receipt["token_count"] <= 300
    assert "Prefers concise technical explanations" in profile
    by_id = {row["id"]: row for row in records}
    assert "sector-amber-4" in by_id["core-fixture-001"]["content"]
    assert "sector-amber-4" not in profile
    assert "append-only records" in by_id["core-fixture-002"]["content"]
    assert "append-only records" not in profile
    assert profile.count("Use memd_memory.recall") == 1
    assert "Use memd_memory for details" not in profile
    assert by_id["core-fixture-002"]["kind"] == "episodic"
    assert not any("project orion" in row["content"].casefold() for row in records)
    assert not any("database" in row["content"].casefold() and "orion" in row["content"].casefold()
                   for row in records)


def test_compact_profile_budget_fallback_keeps_neutral_recall_condition():
    class EmptyClient:
        def inventory(self, _scope):
            return []

    profile, _ = build_core_profile(
        EmptyClient(), {"namespace": "hermes:neutral-test", "access_scope": "private"},
        token_budget=128, token_counter=lambda _text: 1000,
    )
    assert "memd_memory.recall only when the answer depends" in profile
    assert "Do not recall for self-contained questions" in profile
    assert "Use memd_memory for historical details" not in profile


def test_a_b1_b2_configs_load_and_core_profile_stays_opt_in():
    import hermes_yaml as yaml
    from types import SimpleNamespace

    from agent.agent_init import _init_memory

    root = Path(__file__).resolve().parents[2]
    configs = [
        yaml.safe_load("memory:\n  memory_char_limit: 200000\n"),
        yaml.safe_load("memory:\n  provider: hermes-memd\n  memory_char_limit: 200000\n"),
        yaml.safe_load((root / "benchmarks/core_profile_vs_on_demand/B2-CONFIG.yaml").read_text()),
    ]
    assert [config["memory"].get("provider") for config in configs] == [None, "hermes-memd", "hermes-memd"]
    assert [config["memory"].get("experimental_core_profile", {}).get("enabled", False)
            for config in configs] == [False, False, True]
    for config, enabled in zip(configs, (False, False, True)):
        agent = SimpleNamespace(
            enabled_toolsets=[], disabled_toolsets=[], tools=[], valid_tool_names=None,
            _allow_subagent_memd=False,
        )
        _init_memory(agent, config, skip_memory=True, platform="cli")
        assert agent._experimental_core_profile_requested is enabled
        assert agent._core_profile_token_budget == 300


def test_summary_csv_append_preserves_historical_values_and_columns(tmp_path, monkeypatch):
    from benchmarks.core_profile_vs_on_demand import run_live

    monkeypatch.setattr(run_live, "HERE", tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    summary = results / "summary.csv"
    summary.write_text("run_id,variant,historical_total_tokens\nold-run,A,12345\n", encoding="utf-8")
    run_live._append_summary([{"variant": "B2", "scenario": "arithmetic-v1",
                              "category": "arithmetic"}], "new-run")
    with summary.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["run_id"] == "old-run"
    assert rows[0]["historical_total_tokens"] == "12345"
    assert rows[1]["run_id"] == "new-run"


def test_summary_separates_explicit_write_from_historical_retrieval(tmp_path, monkeypatch):
    from benchmarks.core_profile_vs_on_demand import run_live

    monkeypatch.setattr(run_live, "HERE", tmp_path)
    (tmp_path / "results").mkdir()
    run_live._append_summary([{
        "variant": "B2", "scenario": "explicit-write-v1", "category": "explicit-write",
        "memory_required": False, "requires_detailed_retrieval": False,
        "memory_write_expected": True, "memory_tool_trace_enabled": True,
        "memory_tool_trace_complete": True,
        "memory_tool_trace": [{
            "tool": "memd_memory", "operation": "remember", "write_attempted": True,
            "write_succeeded": True,
        }],
    }], "write-run")
    with (tmp_path / "results" / "summary.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["memory_call_appropriate"] == "True"
    assert row["retrieval_decision"] == "explicit_write_committed"
    assert row["memory_write_attempts"] == "1"
    assert row["memory_write_successes"] == "1"
    assert row["memory_retrieval_calls"] == "0"


def test_summary_flags_unrequested_memory_write_on_self_contained_task(tmp_path, monkeypatch):
    from benchmarks.core_profile_vs_on_demand import run_live

    monkeypatch.setattr(run_live, "HERE", tmp_path)
    (tmp_path / "results").mkdir()
    run_live._append_summary([{
        "variant": "B2", "scenario": "arithmetic-v1", "category": "arithmetic",
        "memory_required": False, "requires_detailed_retrieval": False,
        "memory_write_expected": False, "memory_tool_trace_enabled": True,
        "memory_tool_trace_complete": True,
        "memory_tool_trace": [{
            "tool": "memory", "operation": "add", "write_attempted": True,
            "write_succeeded": False, "outcome": "denied",
        }],
    }], "unneeded-write")
    with (tmp_path / "results" / "summary.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["memory_call_appropriate"] == "False"
    assert row["retrieval_decision"] == "unnecessary_memory_write"
