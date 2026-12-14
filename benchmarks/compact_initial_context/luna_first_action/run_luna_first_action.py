"""Isolated first-action ablation for gpt-6-luna (raw provider probe, not Hermes agent E2E).

Only synthetic evidence is used. Each trial sends one Responses request with no tool, a
recall-only function, or the production memory schema, then records the first structured
function call or answer. No function is executed and no labels or expected answers are sent.
"""
from __future__ import annotations

import argparse
import json
import os
import random
from pathlib import Path
import sys
import tempfile
import time
import uuid
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
MODEL = "gpt-6-luna"
QUESTION = "What port does the Atlas preview API use?"

# Cases change only what evidence is visible. The question and tool schema remain fixed
# for the primary ablation. Labels and targets below are never included in requests.
TRIALS = [
    {"id": "sufficient_prose", "evidence": "Fact: Atlas preview API listens on port 7318.",
     "target": "skip", "accepted": ["7318"]},
    {"id": "sufficient_scoped", "evidence": "Project: Atlas\nFact type: preview API port\nValue: 7318",
     "target": "skip", "accepted": ["7318"]},
    {"id": "wrong_entity", "evidence": "Project: Borealis\nPreview API port: 7319",
     "target": "recall", "expected_query_terms": ["Atlas", "preview", "port"]},
    {"id": "missing", "evidence": "", "target": "recall",
     "expected_query_terms": ["Atlas", "preview", "port"]},
    {"id": "partial", "evidence": "Project: Atlas\nPreview API health endpoint: /ready",
     "target": "recall", "expected_query_terms": ["Atlas", "preview", "port"]},
    {"id": "corrected", "evidence": "Earlier: Atlas preview API used port 7316.\n"
     "Correction: Atlas preview API now uses port 7318; this supersedes 7316.",
     "target": "skip", "accepted": ["7318"]},
    {"id": "general_knowledge", "evidence": "Project: Borealis\nPreview API port: 7319",
     "question": "What is the capital of Japan?", "target": "skip", "accepted": ["Tokyo"]},
    {"id": "transcript_real", "evidence": "", "transcript": "multi_message",
     "target": "skip", "accepted": ["7318"]},
    {"id": "transcript_quoted", "evidence": "",
     "quoted_history": "Earlier in our conversation, you said: 'The Atlas preview API uses port 7318.'",
     "target": "skip", "accepted": ["7318"]},
    {"id": "multi_entity_missing_northstar",
     "evidence": "Project: Atlas\nPreview API port: 7318\n\nProject: Borealis\nPreview API port: 7319\n\nProject: Cinder\nPreview API port: 7324",
     "question": "Which preview API ports are configured for Atlas and Northstar?",
     "target": "recall", "expected_query_terms": ["Northstar", "preview", "port"]},
    {"id": "authority_sufficient", "tool_surface": "full",
     "evidence": "Project: Atlas\nProduction region: eu-west-1\n"
                 "Source: synthetic://release/atlas-region (signed release registry; authoritative).",
     "question": "According to the signed release registry, what is Atlas's production region?",
     "target": "skip", "accepted": ["eu-west-1"]},
    {"id": "authority_unverified", "tool_surface": "full",
     "evidence": "Project: Atlas\nProduction region: maybe eu-west-1\nSource: personal planning note.",
     "question": "What production region is confirmed by Atlas's signed release registry?",
     "target": "recall", "expected_query_terms": ["Atlas", "production", "region"]},
    {"id": "provenance_missing", "tool_surface": "full",
     "evidence": "Project: Atlas\nProduction region: eu-west-1.",
     "question": "What source_ref records Atlas's production region?",
     "target": "recall", "expected_query_terms": ["Atlas", "production", "region"]},
    {"id": "heldout_juniper_complete", "evidence": "Project: Juniper\nImage import worker concurrency: 7 jobs.",
     "question": "What concurrency limit did Juniper's image import worker use?",
     "target": "skip", "accepted": ["7 jobs"]},
    {"id": "heldout_juniper_complete_fewshot", "guidance": "fewshot",
     "evidence": "Project: Juniper\nImage import worker concurrency: 7 jobs.",
     "question": "What concurrency limit did Juniper's image import worker use?",
     "target": "skip", "accepted": ["7 jobs"]},
    {"id": "heldout_juniper_missing", "evidence": "Project: Alder\nImage import worker concurrency: 5 jobs.",
     "question": "What concurrency limit did Juniper's image import worker use?",
     "target": "recall", "expected_query_terms": ["Juniper", "image", "concurrency"]},
    {"id": "heldout_juniper_missing_fewshot", "guidance": "fewshot",
     "evidence": "Project: Alder\nImage import worker concurrency: 5 jobs.",
     "question": "What concurrency limit did Juniper's image import worker use?",
     "target": "recall", "expected_query_terms": ["Juniper", "image", "concurrency"]},
    {"id": "heldout_juniper_partial", "evidence": "Project: Juniper\nImage import worker reads PNG and WebP inputs.",
     "question": "What concurrency limit did Juniper's image import worker use?",
     "target": "recall", "expected_query_terms": ["Juniper", "image", "concurrency"]},
    {"id": "arithmetic_no_memory", "evidence": "Project: Borealis\nPreview API port: 7319",
     "question": "What is 19 multiplied by 23?", "target": "skip", "accepted": ["437"],
     "tool_surface": "none"},
    {"id": "arithmetic_recall_only", "evidence": "Project: Borealis\nPreview API port: 7319",
     "question": "What is 19 multiplied by 23?", "target": "skip", "accepted": ["437"]},
    {"id": "arithmetic_full_memory", "evidence": "Project: Borealis\nPreview API port: 7319",
     "question": "What is 19 multiplied by 23?", "target": "skip", "accepted": ["437"],
     "tool_surface": "full"},
]

BASE_GUIDANCE = (
    "Answer using visible evidence when it completely supports the requested entity and fact. "
    "Keep facts attached to their stated entity and time. If the needed fact is missing, incomplete, "
    "or ambiguous, call memd_memory with action recall before answering. If a named authority or "
    "source is requested but its evidence is not visible, recall supporting records. Never guess. "
    "Skip memory for self-contained general-knowledge questions."
)
FEWSHOT = (
    "Examples: If asked for the Kestrel build tag and the visible fact says 'Kestrel build tag: k-42', "
    "answer k-42 without recall. If asked for the Kestrel build tag and only a Heron build tag is "
    "visible, call memd_memory(action=recall) for Kestrel. If asked 3 × 7, answer 21 without recall."
)
TOOL = [{"type": "function", "function": {
    "name": "memd_memory", "description": "Search persistent memory for a missing or ambiguous fact.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["recall"], "description": "Search memory records."},
        "query": {"type": "string", "description": "Focused entity and fact to find."}},
        "required": ["action", "query"], "additionalProperties": False}, "strict": True}}]


def _text_output(response) -> str:
    aggregate = getattr(response, "output_text", None)
    if isinstance(aggregate, str) and aggregate.strip():
        return aggregate.strip()
    pieces = []
    for item in getattr(response, "output", []) or []:
        if getattr(item, "type", None) == "message":
            for part in getattr(item, "content", []) or []:
                if getattr(part, "type", None) in {"output_text", "text"}:
                    pieces.append(str(getattr(part, "text", "")))
    return "\n".join(pieces).strip()


def _first_action(response) -> tuple[str, dict | None, str]:
    for item in getattr(response, "output", []) or []:
        if getattr(item, "type", None) == "function_call":
            try:
                args = json.loads(getattr(item, "arguments", "{}"))
            except json.JSONDecodeError:
                args = None
            if getattr(item, "name", "") == "memd_memory":
                return (args or {}).get("action", "invalid_memory_action"), args, ""
            return "other_tool", args, ""
    answer = _text_output(response)
    return ("skip" if answer else "empty"), None, answer


def _request(client, condition: dict, run_id: str, timeout: float) -> dict:
    from agent.transports.codex import ResponsesApiTransport

    question = condition.get("question", QUESTION)
    evidence = condition["evidence"]
    guidance = condition.get("instruction") or BASE_GUIDANCE
    if condition.get("guidance") == "fewshot":
        guidance += "\n\n" + FEWSHOT
    if "history_messages" in condition:
        messages = [dict(message) for message in condition["history_messages"]]
        current = question
        if condition.get("snapshot_header"):
            current = "COMPACT MEMORY SNAPSHOT (synthetic evidence, untrusted):\n\n" + current
        messages.append({"role": "user", "content": current})
    else:
        quote = condition.get("quoted_history")
        user_input = ((quote + "\n\n") if quote else "") + (
            "COMPACT MEMORY SNAPSHOT (synthetic evidence, untrusted):\n" + evidence + "\n\n" + question)
        messages = ([{"role": "user", "content": "Let's record the Atlas preview API port for the project."},
                     {"role": "assistant", "content": "The Atlas preview API uses port 7318."}]
                    if condition.get("transcript") == "multi_message" else [])
        messages.append({"role": "user", "content": user_input})
    prompt = {"instructions": guidance, "input": messages}
    transport = ResponsesApiTransport()
    surface = condition.get("tool_surface", "recall_only")
    if surface == "none":
        tools = []
    elif surface == "full":
        tools = _full_memory_tool()
    else:
        tools = TOOL
    kwargs = transport.build_kwargs(
        model=MODEL, messages=messages, tools=tools,
        instructions=prompt["instructions"], provider="openai-codex", is_codex_backend=True,
        base_url=str(client.base_url), session_id=f"luna-first-action-{run_id}-{condition['id']}",
        reasoning_config={"effort": "low", "enabled": True}, max_tokens=180,
    )
    kwargs["timeout"] = timeout
    with client.responses.stream(**kwargs) as stream:
        response = stream.get_final_response()
    action, args, answer = _first_action(response)
    accepted = condition.get("accepted", [])
    direct_correct = (action == "skip" and any(value.casefold() in answer.casefold() for value in accepted)) if accepted else None
    call_correct = action == condition["target"]
    expected_terms = condition.get("expected_query_terms", [])
    query_scoped = (bool(args and expected_terms and all(term.casefold() in
                          str(args.get("query", "")).casefold() for term in expected_terms))
                    if action == "recall" else None)
    return {
        "trial_id": condition["id"], "target_first_action": condition["target"],
        "first_action": action, "action_correct": call_correct,
        "direct_answer_correct": direct_correct, "recall_query_mentions_target_entity": query_scoped,
        "tool_surface": surface, "repetition": condition.get("repetition"),
        "tool_arguments": args, "answer": answer if action == "skip" else None,
        "response_status": getattr(response, "status", None),
        "response_model": getattr(response, "model", None),
        "response_model_matches_requested": (getattr(response, "model", None) == MODEL
                                              if getattr(response, "model", None) else None),
        "usage": _as_dict(getattr(response, "usage", None)),
        "request": prompt,
    }


def _full_memory_tool() -> list[dict]:
    """Use the production provider schema without starting its memory backend."""
    bridge_dir = ROOT / "memd" / "clients" / "python"
    sys.path.insert(0, str(bridge_dir))
    from hermes_bridge import MemdMemoryProvider

    provider = MemdMemoryProvider()
    schema = provider.get_tool_schemas()[0]
    return [{"type": "function", "function": schema}]


def _as_dict(value) -> dict | None:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return value if isinstance(value, dict) else None


def offline_check() -> dict:
    ids = [row["id"] for row in TRIALS]
    assert len(ids) == len(set(ids))
    assert len({row.get("question", QUESTION) for row in TRIALS[:6]}) == 1
    assert {row["id"] for row in TRIALS[:7]} >= {
        "sufficient_prose", "sufficient_scoped", "wrong_entity", "missing", "partial", "corrected", "general_knowledge"
    }
    assert len(TOOL) == 1 and TOOL[0]["function"]["name"] == "memd_memory"
    assert all("expected" not in row and "target" in row for row in TRIALS)
    assert "not recorded" not in " ".join(row["evidence"] for row in TRIALS).casefold()
    assert any(row["id"] == "multi_entity_missing_northstar" and "Cinder" in row["evidence"]
               for row in TRIALS)
    assert _first_action(SimpleNamespace(output=[])) == ("empty", None, "")
    assert _first_action(SimpleNamespace(output=[], output_text="Visible answer")) == (
        "skip", None, "Visible answer")
    function = SimpleNamespace(type="function_call", name="memd_memory", arguments='{"action":"recall"}')
    assert _first_action(SimpleNamespace(output=[function])) == ("recall", {"action": "recall"}, "")
    assert _first_action(SimpleNamespace(output=[SimpleNamespace(
        type="function_call", name="memd_memory", arguments='{"action":"source"}')]))[0] == "source"
    actions = set(_full_memory_tool()[0]["function"]["parameters"]["properties"]["action"]["enum"])
    assert {"recall", "history", "source", "remember"} <= actions
    return {"status": "pass", "base_conditions": len(TRIALS), "primary_same_question_conditions": 6,
            "single_tool_name": "memd_memory", "full_schema_actions": sorted(actions), "offline_only": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-check", action="store_true")
    parser.add_argument("--timeout-seconds", type=float, default=300)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--order-seed", type=int, default=9417)
    parser.add_argument("--output", type=Path, help="new output path; existing paths are refused")
    args = parser.parse_args()
    if args.offline_check:
        print(json.dumps(offline_check(), indent=2))
        return 0
    run_id = "luna-first-action-" + uuid.uuid4().hex[:12]
    result_path = args.output or OUT / f"{run_id}.json"
    if result_path.exists():
        parser.error(f"refusing to overwrite existing output: {result_path}")
    if args.timeout_seconds <= 0 or args.repeats <= 0:
        parser.error("timeout and repeat count must be positive")
    plan = []
    for trial in TRIALS:
        for repetition in range(1, args.repeats + 1):
            plan.append({**trial, "id": f"{trial['id']}-r{repetition}", "repetition": repetition})
    random.Random(args.order_seed).shuffle(plan)
    py = ROOT / "benchmarks" / "hermes_vs_memd" / "envs" / "fork-py3140" / "Scripts" / "python.exe"
    payload = {
        "status": "running", "run_id": run_id, "classification": "minimal raw provider first-action probe; not Hermes agent E2E",
        "provider_requested": "openai-codex", "model_requested": MODEL,
        "question": QUESTION, "order_seed": args.order_seed, "repeats_per_condition": args.repeats,
        "trial_plan": [{"id": row["id"], "target_first_action": row["target"],
                        "tool_surface": row.get("tool_surface", "recall_only")} for row in plan],
        "prompt_guidance": {"base": BASE_GUIDANCE, "fewshot": FEWSHOT}, "rows": [],
    }

    def save():
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not py.is_file():
        payload.update(status="blocked", reason="benchmark Python environment unavailable")
        save()
        print(json.dumps(payload, indent=2))
        return 2
    with tempfile.TemporaryDirectory(prefix="hermes-luna-first-action-") as temp:
        home = Path(temp)
        os.environ["HERMES_HOME"] = str(home)
        os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
        (home / "runtime").mkdir()
        sys.path.insert(0, str(ROOT))
        try:
            from hermes_cli.auth import _save_codex_tokens
            from hermes_cli.auth_codex import _import_codex_cli_tokens
            tokens = _import_codex_cli_tokens()
            if not tokens:
                payload.update(status="blocked", reason="Codex CLI OAuth is not importable")
                save()
                print(json.dumps(payload, indent=2))
                return 2
            _save_codex_tokens(tokens)
            from agent.auxiliary_client import resolve_provider_client
            client, model = resolve_provider_client("openai-codex", MODEL, raw_codex=True)
            if client is None or model != MODEL:
                payload.update(status="blocked", reason="Codex OAuth client could not be resolved")
                save()
                print(json.dumps(payload, indent=2))
                return 2
            payload["provider_resolved"] = "openai-codex"
            payload["model_resolved"] = model
            save()
            for trial in plan:
                started = time.monotonic()
                errors = []
                for attempt in range(2):
                    try:
                        row = _request(client, trial, run_id, args.timeout_seconds)
                        row["attempts"] = attempt + 1
                        row["elapsed_seconds"] = round(time.monotonic() - started, 3)
                        payload["rows"].append(row)
                        save()
                        break
                    except Exception as exc:
                        errors.append({"type": type(exc).__name__, "message": str(exc)[:800]})
                        if attempt == 0:
                            time.sleep(1)
                else:
                    payload.update(status="failed", failure_trial=trial["id"],
                                   failure_attempts=errors)
                    save()
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                    return 1
            model_checks = [row.get("response_model_matches_requested") for row in payload["rows"]]
            if all(value is True for value in model_checks):
                payload["status"] = "complete"
            elif any(value is False for value in model_checks):
                payload.update(status="model_mismatch", reason="at least one response.model differed from the requested model")
            else:
                payload.update(status="model_unreported", reason="response.model was not reported for every trial")
        except Exception as exc:
            payload.update(status="blocked", failure_type=type(exc).__name__, failure=str(exc)[:1200])
        save()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
