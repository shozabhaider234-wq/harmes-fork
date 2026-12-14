import copy
import hashlib
import json

import pytest

from agent.codex_responses_adapter import _responses_tools
from tools.mcp_tool_agent import restore_agent_tool_prefix, tool_pin_version
from benchmarks.compact_initial_context.retrieval_guidance import (
    benchmark_memd_schemas, sent_memd_schema_mismatch,
    CLARIFIED_GUIDANCE, CLARIFIED_SNAPSHOT_PREFIX, CONTROL_GUIDANCE, CONTROL_SNAPSHOT_PREFIX,
    ATLAS_VISIBLE_FACT, EXPLICIT_PARTIAL_SNAPSHOT_NOTE, MEMORY_ACTION_GUIDANCE,
    allows_synthetic_diagnostic_capture, exact_request_receipt,
    guidance_receipt, snapshot_prefix_variant, variant_memory_action_schemas,
    variant_snapshot_condition, variant_tool_schemas,
)
from benchmarks.compact_initial_context.run_completion_benchmark import (
    _score_for_guidance_variant, _usage,
)
from benchmarks.hermes_vs_memd.pilot_agent_worker import _safe_failure, memory_call_succeeded


@pytest.fixture
def schemas():
    return [{"name": "memd_memory", "description": "current guidance",
             "parameters": {"type": "object", "properties": {"action": {"enum": ["recall"]}}}},
            {"name": "other", "description": "unchanged", "parameters": {"type": "object"}}]


def test_control_uses_captured_baseline_guidance_without_mutating_provider_schema(schemas):
    original = copy.deepcopy(schemas)
    changed = variant_tool_schemas(schemas, "control")
    assert changed[0]["description"] == CONTROL_GUIDANCE
    changed[0]["description"] = original[0]["description"]
    assert changed == original
    assert schemas == original


def test_production_keeps_baseline_guidance_and_exposes_the_treatment_variant():
    from memd.clients.python.hermes_bridge import MemdMemoryProvider

    current = MemdMemoryProvider().get_tool_schemas()
    assert guidance_receipt(current, "control")["guidance"] == CONTROL_GUIDANCE
    assert current[0]["description"] == CONTROL_GUIDANCE
    assert guidance_receipt(current, "clarified")["guidance"] == CLARIFIED_GUIDANCE


def test_clarified_variant_changes_only_memd_description_and_keeps_schema_identical(schemas):
    original = copy.deepcopy(schemas)
    changed = variant_tool_schemas(schemas, "clarified")
    assert changed[0]["description"] == CLARIFIED_GUIDANCE
    changed[0]["description"] = original[0]["description"]
    assert changed == original
    assert schemas == original


def test_memory_action_variant_changes_only_the_action_description(schemas):
    schemas[0]["parameters"]["properties"]["action"]["description"] = "old selector text"
    original = copy.deepcopy(schemas)
    control = variant_memory_action_schemas(schemas, "control")
    assert "description" not in control[0]["parameters"]["properties"]["action"]
    control[0]["parameters"]["properties"]["action"]["description"] = "old selector text"
    assert control == original
    clarified = variant_memory_action_schemas(schemas, "clarified")
    assert clarified[0]["parameters"]["properties"]["action"]["description"] == MEMORY_ACTION_GUIDANCE
    clarified[0]["parameters"]["properties"]["action"]["description"] = "old selector text"
    assert clarified == original
    assert schemas == original


def test_recall_only_condition_removes_other_action_choices(schemas):
    schemas[0]["parameters"]["properties"]["action"]["enum"] = ["remember", "recall", "source", "history"]
    original = copy.deepcopy(schemas)
    changed = variant_memory_action_schemas(schemas, "recall_only")
    action = changed[0]["parameters"]["properties"]["action"]
    assert action["enum"] == ["recall"]
    assert schemas == original


def test_snapshot_diagnostic_conditions_change_only_the_synthetic_context():
    source = CLARIFIED_SNAPSHOT_PREFIX + 'Known facts: [{"id":"borealis","summary":"Borealis uses 7319."}]'
    receipt = {"selected_memory_ids": ["scope-borealis-port"], "token_budget": 800}
    visible, visible_receipt = variant_snapshot_condition(source, receipt, "atlas_visible")
    assert ATLAS_VISIBLE_FACT in visible
    assert visible_receipt["selected_memory_ids"] == ["scope-borealis-port", "diagnostic-atlas-port"]
    partial, _ = variant_snapshot_condition(source, receipt, "explicit_partial")
    assert EXPLICIT_PARTIAL_SNAPSHOT_NOTE in partial
    baseline, baseline_receipt = variant_snapshot_condition(source, receipt, "baseline")
    assert baseline == source
    assert baseline_receipt["selected_memory_ids"] == receipt["selected_memory_ids"]
    assert receipt["selected_memory_ids"] == ["scope-borealis-port"]


def test_compact_readable_snapshot_preserves_fact_text_and_ids_with_less_prompt_text():
    source = CLARIFIED_SNAPSHOT_PREFIX + (
        'Known facts:\n[{"id":"mem-atlas","summary":"Atlas API uses port 7318.",'
        '"score":0.75,"source_ref":"hermes://long/source/reference/path"},'
        '{"id":"mem-borealis","summary":"Borealis API uses port 7319.",'
        '"score":0.5,"source_ref":"hermes://another/long/source/reference/path"}]'
    )
    candidate, receipt = variant_snapshot_condition(
        source, {"selected_memory_ids": ["mem-atlas", "mem-borealis"]}, "compact_readable")
    assert "- [mem-atlas] Atlas API uses port 7318." in candidate
    assert "- [mem-borealis] Borealis API uses port 7319." in candidate
    assert "source_ref" not in candidate and "0.75" not in candidate
    assert len(candidate) < len(source)
    assert receipt["selected_memory_ids"] == ["mem-atlas", "mem-borealis"]
    assert receipt["diagnostic_snapshot_condition"] == "compact_readable"


def test_guidance_receipt_contains_exact_text_and_stable_sha256(schemas):
    receipt = guidance_receipt(schemas, "clarified")
    assert receipt["guidance"] == CLARIFIED_GUIDANCE
    assert receipt["guidance_sha256"] == hashlib.sha256(CLARIFIED_GUIDANCE.encode()).hexdigest()


def test_snapshot_guidance_variants_replace_only_the_header():
    body = 'Known facts: [{"id":"atlas","summary":"Atlas uses SQLite."}]'
    clarified = CLARIFIED_SNAPSHOT_PREFIX + body
    assert snapshot_prefix_variant(clarified, "control") == CONTROL_SNAPSHOT_PREFIX + body
    assert snapshot_prefix_variant(CONTROL_SNAPSHOT_PREFIX + body, "clarified") == clarified


def test_request_receipt_captures_only_model_visible_fields_not_credentials():
    instructions, request_input, tools = "synthetic guidance", [{"role": "user", "content": "fixture"}], []
    receipt = exact_request_receipt(instructions, request_input, tools)
    assert receipt == {"instructions": instructions, "input": request_input, "tools": tools}
    assert not {"authorization", "headers", "api_key", "oauth"} & set(receipt)


def test_request_receipt_isolated_from_later_snapshot_mutation():
    snapshot = {"lineage_id": "lineage-a", "context_text": "synthetic fact", "selected_memory_ids": ["fixture-id"]}
    receipt = exact_request_receipt("instructions", snapshot, [{"name": "memd_memory"}])
    snapshot["context_text"] = "changed later"
    assert receipt["input"]["context_text"] == "synthetic fact"
    assert receipt["input"]["lineage_id"] == "lineage-a"


def test_exact_diagnostic_capture_rejects_non_synthetic_or_unknown_question_data():
    fixture = {"description": "Synthetic-only evaluation fixture", "questions": [{"id": "A-01"}]}
    assert allows_synthetic_diagnostic_capture(fixture, "A-01")
    assert not allows_synthetic_diagnostic_capture(fixture, "private-session")
    assert not allows_synthetic_diagnostic_capture({"description": "real user data", "questions": fixture["questions"]}, "A-01")


def test_missing_usage_remains_unknown_in_benchmark_receipt():
    receipt = _usage({})
    assert receipt["usage_available"] is False
    assert all(receipt[key] is None for key in (
        "input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens",
        "total_tokens", "api_calls",
    ))


def test_both_guidance_variants_use_the_corrected_b04_scorer():
    task = {"id": "B-04", "accepted": ["characters divided by four"]}
    answer = "Roughly one token per four characters (character count Ã· 4)."
    assert _score_for_guidance_variant(answer, task, "control")
    assert _score_for_guidance_variant(answer, task, "clarified")


def test_unknown_variant_fails_without_mutating_provider_schema(schemas):
    original = copy.deepcopy(schemas)
    with pytest.raises(ValueError, match="guidance variant"):
        variant_tool_schemas(schemas, "production")
    assert schemas == original


def test_startup_failure_diagnostic_keeps_module_import_error_privacy_safe():
    try:
        raise ModuleNotFoundError("No module named 'private/repo/path'", name="benchmarks")
    except ModuleNotFoundError as exc:
        receipt = _safe_failure(exc, "synthetic_capture_validation")

    serialized = json.dumps(receipt)
    assert receipt["exception_class"] == "ModuleNotFoundError"
    assert receipt["failure_stage"] == "synthetic_capture_validation"
    assert receipt["missing_dependency"] == "benchmarks"
    assert receipt["sanitized_error_message"] == "dependency missing"
    assert "private/repo/path" not in serialized
    assert all(set(frame) == {"file", "line", "function"}
               for frame in receipt["traceback_frames"])


@pytest.mark.parametrize("trial, prepared_with, mismatch", [
    ("short", None, True), ("short", "short", False), ("noverify", None, True), ("noverify", "noverify", False)])
def test_resumed_request_is_refused_unless_the_saved_tool_list_carries_the_trial_text(
        trial, prepared_with, mismatch):
    """HER-33: resume sends the tool list saved at preparation, not the one the worker built."""
    from memd.clients.python.hermes_bridge import MemdMemoryProvider
    live = MemdMemoryProvider().get_tool_schemas()

    def built(variant):
        rows = benchmark_memd_schemas(live, variant) if variant else copy.deepcopy(live)
        return [{"type": "function", "function": row} for row in rows]

    class ResumedAgent:
        tools = built(trial)
        valid_tool_names = {tool["function"]["name"] for tool in tools}
        enabled_toolsets = ["memory"]
        disabled_toolsets = None

    agent = ResumedAgent()
    restore_agent_tool_prefix(agent, {"version": tool_pin_version(), "tools": built(prepared_with)})

    intended = benchmark_memd_schemas(live, trial)
    assert sent_memd_schema_mismatch(intended, _responses_tools(agent.tools)) is mismatch


def test_noverify_removes_only_the_two_verify_phrases_from_the_live_text():
    from memd.clients.python.hermes_bridge import MemdMemoryProvider
    live = MemdMemoryProvider().get_tool_schemas()
    changed = variant_tool_schemas(live, "noverify")
    live_query = live[0]["parameters"]["properties"]["query"]["description"]

    assert changed[0]["description"] == live[0]["description"].replace(" or to verify validity", "")
    assert changed[0]["parameters"]["properties"]["query"]["description"] == live_query.replace(" to verify", "")
    assert len(live[0]["description"]) - len(changed[0]["description"]) + len(live_query) - len(
        changed[0]["parameters"]["properties"]["query"]["description"]) == 32
    changed[0]["description"] = live[0]["description"]
    changed[0]["parameters"]["properties"]["query"]["description"] = live_query
    assert changed == live


def test_a_lookup_that_finds_nothing_is_not_scored_as_a_failure():
    """HER-33: history answers with a list, so an empty search was recorded as a tool error."""
    assert memory_call_succeeded("history", json.dumps([]))
    assert memory_call_succeeded("source", json.dumps(None))
    assert not memory_call_succeeded("recall", json.dumps({"error": "daemon unavailable"}))
    assert not memory_call_succeeded("recall", json.dumps([]))
    assert not memory_call_succeeded("history", "not json")
