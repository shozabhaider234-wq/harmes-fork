"""Rescore and summarize one balanced live retrieval-guidance evaluation."""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from run_completion_benchmark import _score_v4

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path, nargs="?", help="benchmark checkpoint JSON")
    args = parser.parse_args()
    if args.checkpoint:
        source = args.checkpoint.resolve()
    else:
        source = max(RESULTS.glob("completion-benchmark-guidance-control-completion-*.json"),
                     key=lambda path: path.stat().st_mtime)
    payload = json.loads(source.read_text(encoding="utf-8"))
    dataset = json.loads((HERE / "model_recall_dataset.json").read_text(encoding="utf-8"))
    questions = {task["id"]: task for task in dataset["questions"]}

    rows = []
    for source_row in payload.get("rows", []):
        row = dict(source_row)
        task = questions[row["question_id"]]
        row["answer_correct_rescored"] = (
            _score_v4(row.get("actual_answer", ""), task) if row.get("completed") is True else None
        )
        rows.append(row)

    def metrics(selected: list[dict]) -> dict:
        completed = [row for row in selected if row.get("completed") is True]
        correct = sum(row.get("answer_correct_rescored") is True for row in completed)
        calls = [int((row.get("memory_tool_calls") or {}).get("memd_memory", 0) or 0)
                 for row in selected]
        token_values = [row.get("usage", {}).get("total_tokens") for row in completed]
        token_values = [value for value in token_values if isinstance(value, int)]
        return {
            "trials": len(selected), "completed": len(completed),
            "timeouts_or_failures": len(selected) - len(completed),
            "correct_completed": correct,
            "accuracy_completed": round(correct / len(completed), 3) if completed else None,
            "trials_with_memory_calls": sum(value > 0 for value in calls),
            "memory_tool_calls": sum(calls),
            "median_total_tokens": statistics.median(token_values) if token_values else None,
        }

    conditions = ("baseline", "short_prompt")
    categories = sorted({row["category"] for row in rows})
    incorrect = [{
        "question_id": row["question_id"], "category": row["category"],
        "condition": row.get("diagnostic_condition"),
        "repetition": row.get("diagnostic_repetition"),
        "answer": row.get("actual_answer"),
        "memory_tool_calls": row.get("memory_tool_calls"),
        "expected_fact_present": (row.get("compact_initial_context") or {}).get("expected_fact_present"),
    } for row in rows if row.get("completed") is True and row.get("answer_correct_rescored") is False]
    failures = [{
        "question_id": row["question_id"], "category": row["category"],
        "condition": row.get("diagnostic_condition"),
        "repetition": row.get("diagnostic_repetition"),
        "failure_category": row.get("failure_category"),
        "provider_error": row.get("provider_error"),
    } for row in rows if row.get("completed") is not True]
    paired = {}
    for row in rows:
        key = (row["question_id"], row.get("diagnostic_repetition"))
        paired.setdefault(key, {})[row.get("diagnostic_condition")] = row
    complete_pairs = [(key, pair) for key, pair in paired.items()
                      if all(condition in pair and pair[condition].get("completed") is True
                             for condition in conditions)]
    pair_metrics = {
        "completed_question_repetitions": len(complete_pairs),
        "baseline_correct": sum(pair["baseline"].get("answer_correct_rescored") is True
                                 for _, pair in complete_pairs),
        "short_prompt_correct": sum(pair["short_prompt"].get("answer_correct_rescored") is True
                                     for _, pair in complete_pairs),
        "same_correctness_outcome": sum(
            pair["baseline"].get("answer_correct_rescored") is pair["short_prompt"].get("answer_correct_rescored")
            for _, pair in complete_pairs
        ),
        "paired_memory_call_totals": {
            condition: sum(int((pair[condition].get("memory_tool_calls") or {}).get("memd_memory", 0) or 0)
                           for _, pair in complete_pairs)
            for condition in conditions
        },
    }
    summary = {
        "source_checkpoint": str(source), "run_id": payload.get("run_id"),
        "model": payload.get("model"), "provider": payload.get("provider"),
        "status": payload.get("status"), "total_rows": len(rows),
        "by_condition": {condition: metrics([r for r in rows if r.get("diagnostic_condition") == condition])
                         for condition in conditions},
        "paired_metrics": pair_metrics,
        "by_category_and_condition": {
            category: {condition: metrics([r for r in rows
                                           if r.get("category") == category
                                           and r.get("diagnostic_condition") == condition])
                       for condition in conditions}
            for category in categories
        },
        "visible_or_general_memory_calls": {
            condition: metrics([r for r in rows
                                if r.get("diagnostic_condition") == condition
                                and (r.get("category") in {"compact_initial_context", "general_knowledge_control"})])
            for condition in conditions
        },
        "missing_context_retrieval_cases": {
            condition: metrics([r for r in rows
                                if r.get("diagnostic_condition") == condition
                                and r.get("category") in {"dynamic_retrieval", "scope_distractors"}
                                and (r.get("compact_initial_context") or {}).get("expected_fact_present") is False])
            for condition in conditions
        },
        "incorrect_completed_rows": incorrect,
        "incomplete_rows": failures,
    }
    output_json = RESULTS / f"balanced-retrieval-summary-{payload.get('run_id', 'unknown')}.json"
    output_md = output_json.with_suffix(".md")
    output_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Balanced live retrieval-guidance evaluation",
        "",
        f"Model: {summary['model']} via {summary['provider']}. Run: `{summary['run_id']}`.",
        f"Rows: {len(rows)}. Checkpoint status: `{summary['status']}`.",
        "Scores below use the corrected abstention and Unicode-normalized scorer.",
        "",
        "| Group | Prompt | Trials | Completed | Correct / completed | Memory-call trials | Calls | Median tokens |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for category, by_condition in summary["by_category_and_condition"].items():
        for condition in conditions:
            item = by_condition[condition]
            lines.append(
                f"| {category} | {condition} | {item['trials']} | {item['completed']} | "
                f"{item['correct_completed']} / {item['completed']} | "
                f"{item['trials_with_memory_calls']} | {item['memory_tool_calls']} | "
                f"{item['median_total_tokens']} |"
            )
    lines.extend(("", "## Overall", "", "| Prompt | Trials | Completed | Correct / completed | Memory-call trials | Calls | Median tokens |",
                  "|---|---:|---:|---:|---:|---:|---:|"))
    for condition in conditions:
        item = summary["by_condition"][condition]
        lines.append(
            f"| {condition} | {item['trials']} | {item['completed']} | "
            f"{item['correct_completed']} / {item['completed']} | "
            f"{item['trials_with_memory_calls']} | {item['memory_tool_calls']} | "
            f"{item['median_total_tokens']} |"
        )
    lines.extend((
        "",
        f"Paired comparison: {pair_metrics['completed_question_repetitions']} matched question repetitions "
        f"completed in both conditions; both prompts were correct on "
        f"{pair_metrics['baseline_correct']} / {pair_metrics['completed_question_repetitions']} and "
        f"{pair_metrics['short_prompt_correct']} / {pair_metrics['completed_question_repetitions']}, "
        f"with the same correctness outcome on {pair_metrics['same_correctness_outcome']} pairs.",
    ))
    lines.extend(("", "See the JSON artifact for grouped metrics and the source checkpoint for per-trial traces.", ""))
    output_md.write_text("\n".join(lines), encoding="utf-8")
    print(output_md)
    print(output_json)
    print(json.dumps(summary["by_condition"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
