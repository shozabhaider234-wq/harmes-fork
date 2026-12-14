"""Run the same two provider-backed fixtures used by the historical B1 pilot."""
from __future__ import annotations

import json
import argparse
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))
sys.path.insert(0, str(ROOT))

from agent.model_metadata import estimate_tokens_rough
from benchmarks.core_profile_vs_on_demand.synthetic_dataset import task_cases, write_fixture
from benchmarks.hermes_vs_memd.pilot_prepare import FORK_PY, PROFILES, seed
from benchmarks.hermes_vs_memd.run_pilot_live import run_one


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("legacy", "compact"), default="compact")
    variant = parser.parse_args().variant
    run_id = f"{variant}-context-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = Path(__file__).parent / "results" / run_id
    out.mkdir(parents=True)
    memory_path, _ = write_fixture(out / "fixtures")
    records = [json.loads(row) for row in memory_path.read_text(encoding="utf-8").splitlines()]
    tasks = [task for task in task_cases() if task["id"] in {"arithmetic-v1", "implicit-recall-v1"}]
    rows = []
    for index, task in enumerate(tasks):
        home = PROFILES / f"hermes-compact-bench-{run_id[-8:]}-{index}"
        seed(ROOT, FORK_PY, home, "B", records, data_path=memory_path)
        config = "memory:\n  provider: hermes-memd\n  memory_char_limit: 200000\n"
        if variant == "compact":
            config += "  compact_initial_context:\n    enabled: true\n    token_budget: 800\n"
        (home / "config.yaml").write_text(config, encoding="utf-8")
        result = run_one("B", task, home, out / "tasks" / task["id"], 1, False, trace_memory_tools=True)
        usage = result.get("provider_usage_observation") or {}
        normalized = usage.get("normalized") or {}
        diagnostic = result.get("diagnostic") or {}
        native_blocks = diagnostic.get("native_memory_prompt_blocks") or {}
        frozen_memory_tokens = sum(block.get("context_token_estimate", 0) or 0
                                   for block in native_blocks.values())
        db_path = home / "state.db"
        context_receipt = None
        prompt_tokens_estimate = None
        if db_path.is_file():
            with sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True) as conn:
                conn.row_factory = sqlite3.Row
                context_receipt = conn.execute(
                    "SELECT s.session_id, s.lineage_id, s.snapshot_hash, s.token_count, s.token_budget, "
                    "s.selected_memory_ids, d.token_count_method, d.selected_memory_count, d.truncated, d.budget_respected, "
                    "d.generation_elapsed_ms "
                    "FROM initial_context_snapshots s LEFT JOIN initial_context_snapshot_diagnostics d "
                    "ON d.session_id = s.session_id ORDER BY s.created_at DESC LIMIT 1"
                ).fetchone()
                prompt = conn.execute(
                    "SELECT COALESCE(sp.prompt, s.system_prompt) AS prompt FROM sessions s "
                    "LEFT JOIN system_prompts sp ON sp.hash=s.system_prompt_hash "
                    "ORDER BY s.started_at DESC LIMIT 1"
                ).fetchone()
                if prompt and prompt["prompt"]:
                    prompt_tokens_estimate = estimate_tokens_rough(prompt["prompt"])
        rows.append({
            "task_id": task["id"],
            "answer_correct": result.get("answer_correct"),
            "provider_call_count": usage.get("provider_call_count"),
            "provider_total_input_tokens": normalized.get("provider_total_input_tokens"),
            "cached_input_tokens": normalized.get("cached_input_tokens"),
            "uncached_input_tokens": normalized.get("uncached_input_tokens"),
            "output_tokens": normalized.get("output_tokens"),
            "provider_total_tokens": normalized.get("provider_total_tokens"),
            "initial_context_token_estimate": context_receipt["token_count"] if context_receipt else None,
            "initial_context_budget": context_receipt["token_budget"] if context_receipt else None,
            "initial_context_snapshot": ({
                "snapshot_id": context_receipt["snapshot_hash"],
                "lineage_id": context_receipt["lineage_id"],
                "token_budget": context_receipt["token_budget"],
                "token_count": context_receipt["token_count"],
                "token_count_method": context_receipt["token_count_method"] or "unavailable_legacy_receipt",
                "selected_memory_count": context_receipt["selected_memory_count"]
                    if context_receipt["selected_memory_count"] is not None
                    else len(json.loads(context_receipt["selected_memory_ids"])),
                "truncated": bool(context_receipt["truncated"]) if context_receipt["truncated"] is not None else None,
                "budget_respected": bool(context_receipt["budget_respected"])
                    if context_receipt["budget_respected"] is not None
                    else context_receipt["token_count"] <= context_receipt["token_budget"],
                "generation_elapsed_ms": context_receipt["generation_elapsed_ms"],
            } if context_receipt else None),
            "frozen_memory_profile_token_estimate": frozen_memory_tokens or None,
            "system_prompt_token_estimate": prompt_tokens_estimate,
            "memory_tool_calls": len(result.get("memory_tool_trace") or []),
            "dynamic_retrieval_tokens": None,
            "actual_cost": None,
        })
    report = {
        "run_id": run_id,
        "provider": "openai-codex",
        "model": "gpt-6-luna",
        "authentication": "existing Codex OAuth",
        "dataset_records": len(records),
        "workload": "new isolated session; arithmetic-v1 and implicit-recall-v1; provider tool loop enabled",
        "variant": variant,
        "rows": rows,
        "limitations": [
            "This pilot does not exercise memory writes, compaction, lineage rotation, or resume.",
            "System prompt and compact context counts use Hermes' local rough estimator/ContextBuilder receipt, not provider-reported tokenization.",
            "Provider usage is reported when the endpoint returns it; dynamic retrieval body tokens and actual billing are unavailable.",
        ],
    }
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"raw_directory": str(out), "rows": rows}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
