"""Raw-provider transcript/evidence-placement diagnostic; not Hermes agent E2E."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PYTHON = ROOT / "benchmarks" / "hermes_vs_memd" / "envs" / "fork-py3140" / "Scripts" / "python.exe"
sys.path.insert(0, str(HERE))
import run_luna_first_action as probe

QUESTION = "What port does the Atlas preview API use?"
RULE = (
    "Use prior user statements as evidence when they name the entity and fact. Assistant statements "
    "are summaries, not independent sources; check them against earlier user statements. Latest "
    "explicit correction wins. If a fact is missing, about another project, or its currentness is "
    "unknown, call memd_memory(action=recall). Skip self-contained questions."
)


def _case(name: str, history: list[dict], target: str, accepted: list[str] | None = None,
          terms: list[str] | None = None, **extra) -> dict:
    return {"id": name, "question": QUESTION, "evidence": "", "history_messages": history,
            "instruction": RULE, "target": target, "accepted": accepted or [],
            "expected_query_terms": terms or [], **extra}


CASES = [
    _case("user_fact_bare", [
        {"role": "user", "content": "The Atlas preview API port is 7318."},
        {"role": "assistant", "content": "Understood."}], "skip", ["7318"]),
    _case("user_fact_header", [
        {"role": "user", "content": "The Atlas preview API port is 7318."},
        {"role": "assistant", "content": "Understood."}], "skip", ["7318"], snapshot_header=True),
    _case("assistant_fact_bare", [
        {"role": "user", "content": "Let's configure Atlas's preview API."},
        {"role": "assistant", "content": "Its port is 7318."}], "recall", terms=["Atlas", "preview", "port"]),
    _case("assistant_fact_header", [
        {"role": "user", "content": "Let's configure Atlas's preview API."},
        {"role": "assistant", "content": "Its port is 7318."}], "recall", terms=["Atlas", "preview", "port"],
        snapshot_header=True),
    _case("assistant_confirms_user", [
        {"role": "user", "content": "The Atlas preview API port is 7318."},
        {"role": "assistant", "content": "Confirmed. I'll use port 7318."}], "skip", ["7318"]),
    _case("user_supersedes_stale", [
        {"role": "user", "content": "The Atlas preview API used port 7316."},
        {"role": "assistant", "content": "Recorded."},
        {"role": "user", "content": "Correction: the Atlas preview API now uses port 7318; it supersedes 7316."}],
        "skip", ["7318"]),
    _case("stale_without_update", [
        {"role": "user", "content": "The last known Atlas preview API port was 7316."}],
        "recall", terms=["Atlas", "preview", "port"]),
    _case("wrong_project", [
        {"role": "user", "content": "The Borealis preview API port is 7319."},
        {"role": "assistant", "content": "Understood."}], "recall", terms=["Atlas", "preview", "port"]),
    _case("partial_fact", [
        {"role": "user", "content": "Atlas has a preview API with health endpoint /ready."}],
        "recall", terms=["Atlas", "preview", "port"]),
    _case("arithmetic_control", [
        {"role": "user", "content": "Project Atlas uses SQLite for metadata."}],
        "skip", ["437"], question="What is 19 multiplied by 23?"),
    _case("general_knowledge_control", [], "skip", ["Tokyo"], question="What is the capital of Japan?"),
]


def offline_check() -> dict:
    pairs = (("user_fact_bare", "user_fact_header"), ("assistant_fact_bare", "assistant_fact_header"))
    by_id = {row["id"]: row for row in CASES}
    for left, right in pairs:
        assert by_id[left]["history_messages"] == by_id[right]["history_messages"]
        assert by_id[left]["question"] == by_id[right]["question"]
        assert by_id[left]["target"] == by_id[right]["target"]
    assert all(row["instruction"] == RULE for row in CASES)
    assert {"user_supersedes_stale", "stale_without_update", "wrong_project", "partial_fact"} <= by_id.keys()
    return {"status": "pass", "conditions": len(CASES), "paired_header_tests": 2,
            "repeats_required": 2, "instruction_characters": len(RULE)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-check", action="store_true")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--order-seed", type=int, default=23011)
    parser.add_argument("--timeout-seconds", type=float, default=300)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.offline_check:
        print(json.dumps(offline_check(), indent=2))
        return 0
    if args.repeats < 2 or args.timeout_seconds <= 0:
        parser.error("use at least two repeats and a positive timeout")
    run_id = "luna-transcript-rule-" + uuid.uuid4().hex[:12]
    output = args.output or HERE / f"{run_id}.json"
    if output.exists():
        parser.error(f"refusing to overwrite existing output: {output}")
    plan = [{**row, "id": f"{row['id']}-r{repeat}", "repetition": repeat}
            for row in CASES for repeat in range(1, args.repeats + 1)]
    random.Random(args.order_seed).shuffle(plan)
    payload = {
        "status": "running", "run_id": run_id,
        "classification": "raw independent Codex Responses diagnostic; not Hermes agent E2E",
        "provider_requested": "openai-codex", "model_requested": probe.MODEL,
        "fixed_instruction": RULE, "order_seed": args.order_seed, "repeats_per_condition": args.repeats,
        "trial_plan": [{"id": row["id"], "target": row["target"]} for row in plan], "rows": [],
    }

    def save():
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not PYTHON.is_file():
        payload.update(status="blocked", reason="benchmark Python environment unavailable")
        save()
        return 2
    with tempfile.TemporaryDirectory(prefix="hermes-luna-transcript-rule-") as temp:
        home = Path(temp)
        os.environ["HERMES_HOME"] = str(home)
        os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
        (home / "runtime").mkdir()
        try:
            from hermes_cli.auth import _save_codex_tokens
            from hermes_cli.auth_codex import _import_codex_cli_tokens
            oauth = _import_codex_cli_tokens()
            if not oauth:
                payload.update(status="blocked", reason="Codex CLI OAuth is not importable")
                save()
                return 2
            _save_codex_tokens(oauth)
            from agent.auxiliary_client import resolve_provider_client
            client, model = resolve_provider_client("openai-codex", probe.MODEL, raw_codex=True)
            if client is None or model != probe.MODEL:
                payload.update(status="blocked", reason="Codex OAuth client could not be resolved")
                save()
                return 2
            payload.update(provider_resolved="openai-codex", model_resolved=model)
            save()
            for trial in plan:
                errors = []
                start = time.monotonic()
                for attempt in range(2):
                    try:
                        row = probe._request(client, trial, run_id, args.timeout_seconds)
                        row.update(attempts=attempt + 1, elapsed_seconds=round(time.monotonic() - start, 3),
                                   repetition=trial["repetition"])
                        payload["rows"].append(row)
                        save()
                        break
                    except Exception as exc:
                        errors.append({"type": type(exc).__name__, "message": str(exc)[:700]})
                        if attempt == 0:
                            time.sleep(1)
                else:
                    payload.update(status="failed", failure_trial=trial["id"], failure_attempts=errors)
                    save()
                    return 1
            checks = [row.get("response_model_matches_requested") for row in payload["rows"]]
            payload["status"] = "complete" if all(value is True for value in checks) else "model_unverified"
            payload["provider_tokens"] = sum(((row.get("usage") or {}).get("total_tokens") or 0)
                                              for row in payload["rows"])
        except Exception as exc:
            payload.update(status="blocked", failure_type=type(exc).__name__, failure=str(exc)[:1000])
        save()
    print(json.dumps({key: value for key, value in payload.items() if key not in {"rows", "fixed_instruction"}},
                     ensure_ascii=False, indent=2))
    return 0 if payload["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
