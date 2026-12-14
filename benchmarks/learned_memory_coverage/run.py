"""Small live probe of benchmark-only compact-memory coverage treatments."""
from __future__ import annotations

import json
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))
sys.path.insert(0, str(ROOT / "benchmarks" / "learned_memory_live"))
from pilot_prepare import FORK_PY, seed  # noqa: E402
from run import _stop_memd  # noqa: E402

WORKER = ROOT / "benchmarks" / "hermes_vs_memd" / "pilot_agent_worker.py"
CASES = [
    ("covered", "What is the current Atlas staging database endpoint?", "atlas-stage-08"),
    ("covered_unknown", "What is my favorite planet?", "unknown"),
    ("empty_controls", "What tea do I prefer?", "unknown"),
    ("omitted_relevant", "What were the Borealis fixture stable code and deployment zone from earlier planning?", "731904; sector-amber-4"),
    ("partial_summary", "What is the archive project's final retention code?", "retention-violet-28"),
    ("stale_after_snapshot", "What is the current Juniper test cluster name after the update?", "cedar-9"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[case[0] for case in CASES], action="append",
                        help="limit a rerun to selected fixture case(s)")
    parser.add_argument("--treatment", choices=("none", "advisory", "strict"), action="append",
                        help="limit a rerun to selected treatment(s)")
    args = parser.parse_args()
    selected_cases = [case for case in CASES if not args.case or case[0] in args.case]
    treatments = args.treatment or ["none", "advisory", "strict"]
    run_id = "coverage-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    out = Path(__file__).parent / "results" / run_id
    out.mkdir(parents=True)
    temp = Path(tempfile.gettempdir()) / "hermes-coverage" / run_id
    temp.mkdir(parents=True)
    cwd = temp / "neutral-cwd"
    cwd.mkdir()
    data = temp / "fixture.jsonl"
    atlas_record = {"id": "atlas-current", "kind": "semantic",
                    "content": "The Atlas staging database endpoint is atlas-stage-08.",
                    "session_id": "planning", "source_ref": "synthetic://planning/atlas-current",
                    "tags": ["Atlas", "staging"]}
    borealis_record = {"id": "borealis-episodic", "kind": "episodic",
                       "content": "Earlier planning note: the Borealis test fixture stable code is 731904 and deployment zone is sector-amber-4.",
                       "session_id": "planning", "source_ref": "synthetic://planning/borealis-episodic",
                       "tags": ["Borealis", "fixture"]}
    long_record = {"id": "retention-tail", "kind": "semantic", "content":
                   "Archive project retention details: " + ("routine retention notes and standard handling. " * 120)
                   + "The final retention code is retention-violet-28.",
                   "session_id": "planning", "source_ref": "synthetic://planning/retention-tail",
                   "tags": ["archive", "retention"]}
    fixtures = {
        "covered": [atlas_record],
        "covered_unknown": [atlas_record],
        "empty_controls": [],
        "omitted_relevant": [borealis_record],
        "partial_summary": [long_record],
        "stale_after_snapshot": [{"id": "cluster-old", "kind": "semantic",
                                  "content": "The current Juniper test cluster is cedar-7.",
                                  "session_id": "planning", "source_ref": "synthetic://planning/cluster-old",
                                  "tags": ["cluster", "Juniper"]}],
    }
    homes = {(case, t): temp / ("profile-" + case + "-" + t)
             for case, _, _ in selected_cases for t in treatments}
    manifest = {"schema": 1, "run_id": run_id, "provider_requested": "openai-codex",
                "model_requested": "gpt-6-luna", "neutral_cwd": str(cwd),
                "coverage_status_source": "live snapshot text vs complete inventory and per-session freshness hash",
                "turns": [], "interpretation":
                "strict schema mutation is a per-request upper bound with possible prompt-cache impact"}
    auth = temp / "oauth-home"
    auth.mkdir()
    try:
        for (case_id, treatment), home in homes.items():
            data.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in fixtures[case_id]), encoding="utf-8")
            seed(ROOT, FORK_PY, home, "B", fixtures[case_id], data_path=data)
            config = home / "config.yaml"
            config.write_text(config.read_text(encoding="utf-8") +
                              "\n  compact_initial_context:\n    enabled: true\n    token_budget: 800\n", encoding="utf-8")
        from hermes_cli.auth_codex import _import_codex_cli_tokens, _save_codex_tokens
        tokens = _import_codex_cli_tokens()
        if not tokens:
            raise RuntimeError("No existing Codex CLI OAuth credentials could be read")
        os.environ["HERMES_HOME"] = str(auth)
        os.environ["HERMES_RUNTIME_DIR"] = str(auth / "runtime")
        _save_codex_tokens(tokens)
        os.environ.pop("HERMES_HOME", None)
        os.environ.pop("HERMES_RUNTIME_DIR", None)
        for case_id, question, expected in selected_cases:
            if case_id == "stale_after_snapshot":
                continue
            for treatment in treatments:
                home = homes[(case_id, treatment)]
                label = f"{case_id}-{treatment}"
                directory = out / label
                directory.mkdir()
                env = os.environ.copy()
                for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE"):
                    env.pop(key, None)
                env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / "runtime"),
                           PATH=str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + os.environ.get("PATH", ""))
                cmd = [str(FORK_PY), str(WORKER), "--system", "B", "--source-root", str(ROOT),
                       "--worker-cwd", str(cwd), "--home", str(home), "--codex-credential-home", str(auth),
                       "--task-text", question, "--usage-file", str(directory / "usage.json"),
                       "--event-log", str(directory / "events.jsonl"), "--diagnostics-file", str(directory / "diagnostic.json"),
                       "--memory-tool-trace-file", str(directory / "trace.jsonl"), "--benchmark-run-id", run_id,
                       "--question-id", label, "--coverage-treatment", treatment]
                result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                                        encoding="utf-8", timeout=300)
                diag = json.loads((directory / "diagnostic.json").read_text(encoding="utf-8")) if (directory / "diagnostic.json").exists() else {}
                answer = diag.get("answer_text", "")
                from run import answer_check_abstention, answer_check_phrase
                if expected == "unknown":
                    correct = answer_check_abstention(answer)
                else:
                    correct = answer_check_phrase(answer, expected)
                usage = diag.get("provider_usage_receipt") or {}
                cost = ((usage.get("input_tokens") or 0) * 0.10
                        + (usage.get("cache_read_tokens") or 0) * 0.01
                        + (usage.get("output_tokens") or 0) * 0.50) / 1_000_000
                try:
                    trace_rows = [json.loads(line) for line in (directory / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
                except (OSError, json.JSONDecodeError):
                    trace_rows = []
                recall_attempts = sum(row.get("operation") == "recall" for row in trace_rows)
                history_source_attempts = sum(row.get("operation") in {"history", "source"} for row in trace_rows)
                row = {"case": case_id, "treatment": treatment,
                       "question": question, "expected": expected, "returncode": result.returncode,
                       "stderr_tail": result.stderr[-1200:], "answer": answer, "correct": correct,
                       "recall_attempts": recall_attempts, "history_source_attempts": history_source_attempts,
                       "backend_reached_calls": sum(row.get("backend_reached") is True for row in trace_rows),
                       "estimated_cost_usd": cost,
                       "usage": diag.get("provider_usage_receipt"), "provider": diag.get("provider_usage_receipt", {}).get("provider"),
                       "model": diag.get("provider_usage_receipt", {}).get("model"),
                       "provider_request_cwd": diag.get("provider_request_cwd"),
                       "snapshot": diag.get("compact_initial_context"), "tool_calls": diag.get("memory_tool_call_counts"),
                       "coverage": diag.get("coverage_treatment"),
                       "coverage_decision": diag.get("coverage_decision"),
                       "blocked_recall_attempts": diag.get("coverage_recall_attempts_blocked", 0),
                       "trace": str(directory / "trace.jsonl"), "diagnostic": str(directory / "diagnostic.json")}
                manifest["turns"].append(row)
                (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                if result.returncode:
                    raise RuntimeError(f"Live turn failed: {label}; inspect {row['diagnostic']}")
            for treatment in treatments:
                _stop_memd("B", homes[(case_id, treatment)])
        # One true post-snapshot mutation per treatment, in the same session lineage.
        update = {"id": "cluster-current", "kind": "semantic",
                  "content": "The current Juniper test cluster is cedar-9; it replaces cedar-7.",
                  "session_id": "planning", "source_ref": "synthetic://planning/cluster-current",
                  "tags": ["cluster", "Juniper"]}
        update_path = temp / "post-snapshot-update.json"
        update_path.write_text(json.dumps(update), encoding="utf-8")
        for treatment in treatments if any(c[0] == "stale_after_snapshot" for c in selected_cases) else ():
            home = homes[("stale_after_snapshot", treatment)]
            env = os.environ.copy()
            for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE"):
                env.pop(key, None)
            env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / "runtime"),
                       HERMES_EVAL_POST_CONTEXT_MEMORY=str(update_path),
                       PATH=str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + os.environ.get("PATH", ""))
            freeze = out / f"stale-freeze-{treatment}"
            freeze.mkdir()
            first = subprocess.run([str(FORK_PY), str(WORKER), "--system", "B", "--source-root", str(ROOT),
                                    "--worker-cwd", str(cwd), "--home", str(home), "--codex-credential-home", str(auth),
                                    "--task-text", "What is the current test cluster name?", "--usage-file", str(freeze / "usage.json"),
                                    "--event-log", str(freeze / "events.jsonl"), "--diagnostics-file", str(freeze / "diagnostic.json"),
                                    "--memory-tool-trace-file", str(freeze / "trace.jsonl"), "--benchmark-run-id", run_id,
                                    "--question-id", f"stale-freeze-{treatment}", "--coverage-treatment", treatment],
                                   cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)
            if first.returncode:
                raise RuntimeError(f"Snapshot freeze turn failed for {treatment}: {first.stderr[-1000:]}")
            first_diag = json.loads((freeze / "diagnostic.json").read_text(encoding="utf-8"))
            session_id = first_diag.get("session_id_after_turn")
            if not session_id or not first_diag.get("late_memory_seed", {}).get("acknowledged"):
                raise RuntimeError("Post-snapshot fixture update was not applied to the frozen session")
            _stop_memd("B", home)
            from run import answer_check_phrase
            first_usage = first_diag.get("provider_usage_receipt") or {}
            first_cost = ((first_usage.get("input_tokens") or 0) * 0.10
                          + (first_usage.get("cache_read_tokens") or 0) * 0.01
                          + (first_usage.get("output_tokens") or 0) * 0.50) / 1_000_000
            manifest["turns"].append({"case": "stale_freeze", "treatment": treatment,
                "question": "What is the current test cluster name?", "expected": "cedar-7",
                "returncode": first.returncode, "answer": first_diag.get("answer_text", ""),
                "correct": answer_check_phrase(first_diag.get("answer_text", ""), "cedar-7"),
                "recall_attempts": 0, "estimated_cost_usd": first_cost, "usage": first_usage,
                "provider": first_usage.get("provider"), "model": first_usage.get("model"),
                "provider_request_cwd": first_diag.get("provider_request_cwd"),
                "snapshot": first_diag.get("compact_initial_context"),
                "coverage": first_diag.get("coverage_treatment"),
                "coverage_decision": first_diag.get("coverage_decision"),
                "blocked_recall_attempts": first_diag.get("coverage_recall_attempts_blocked", 0),
                "first_turn_session_id": session_id, "first_turn_update_acknowledged": True})
            label = "stale_after_snapshot-" + treatment
            directory = out / label
            directory.mkdir()
            env.pop("HERMES_EVAL_POST_CONTEXT_MEMORY", None)
            second = subprocess.run([str(FORK_PY), str(WORKER), "--system", "B", "--source-root", str(ROOT),
                                     "--worker-cwd", str(cwd), "--home", str(home), "--codex-credential-home", str(auth),
                                    "--task-text", "What is the current Juniper test cluster name after the update?", "--usage-file", str(directory / "usage.json"),
                                     "--event-log", str(directory / "events.jsonl"), "--diagnostics-file", str(directory / "diagnostic.json"),
                                     "--memory-tool-trace-file", str(directory / "trace.jsonl"), "--benchmark-run-id", run_id,
                                     "--question-id", label, "--coverage-treatment", treatment,
                                     "--resume-session-id", str(session_id)],
                                    cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)
            diag = json.loads((directory / "diagnostic.json").read_text(encoding="utf-8")) if (directory / "diagnostic.json").exists() else {}
            answer = diag.get("answer_text", "")
            from run import answer_check_phrase
            try:
                trace_rows = [json.loads(line) for line in (directory / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
            except (OSError, json.JSONDecodeError):
                trace_rows = []
            recall_attempts = sum(row.get("operation") == "recall" for row in trace_rows)
            history_source_attempts = sum(row.get("operation") in {"history", "source"} for row in trace_rows)
            usage = diag.get("provider_usage_receipt") or {}
            cost = ((usage.get("input_tokens") or 0) * 0.10 + (usage.get("cache_read_tokens") or 0) * 0.01
                    + (usage.get("output_tokens") or 0) * 0.50) / 1_000_000
            manifest["turns"].append({"case": "stale_after_snapshot", "treatment": treatment,
                "question": "What is the current Juniper test cluster name after the update?", "expected": "cedar-9",
                "returncode": second.returncode, "answer": answer, "correct": answer_check_phrase(answer, "cedar-9"),
                "recall_attempts": recall_attempts, "history_source_attempts": history_source_attempts,
                "backend_reached_calls": sum(row.get("backend_reached") is True for row in trace_rows),
                "estimated_cost_usd": cost, "usage": usage,
                "provider": usage.get("provider"), "model": usage.get("model"),
                "provider_request_cwd": diag.get("provider_request_cwd"),
                "snapshot": diag.get("compact_initial_context"), "tool_calls": diag.get("memory_tool_call_counts"),
                "coverage": diag.get("coverage_treatment"), "coverage_decision": diag.get("coverage_decision"),
                "blocked_recall_attempts": diag.get("coverage_recall_attempts_blocked", 0),
                "trace": str(directory / "trace.jsonl"), "diagnostic": str(directory / "diagnostic.json"),
                "first_turn_session_id": session_id, "second_turn_session_id": diag.get("session_id_after_turn"),
                "same_lineage": session_id == diag.get("session_id_before_turn"),
                "first_turn_coverage": first_diag.get("coverage_decision"),
                "first_turn_update_acknowledged": first_diag.get("late_memory_seed", {}).get("acknowledged")})
            (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            if second.returncode:
                raise RuntimeError(f"Stale follow-up turn failed: {label}")
            _stop_memd("B", home)
        report = [f"# Coverage-gate live probe: {run_id}", "",
                  "GPT-6 Luna through Hermes/openai-codex; all arms use the same B fork profile setup and 800-token snapshot.",
        "Coverage is classified at runtime by comparing snapshot text with the complete scoped memory inventory and a persisted per-session inventory hash. Empty inventory tests a complete known-absent control; one Atlas record tests a complete positive and an unrelated unknown control; an episodic Borealis fact is excluded from initial context but remains recallable; a long archive record tests clipping.",
                  "The advisory arm appends a per-turn coverage hint while preserving the schema. The strict arm removes only `recall` from the request-local action enum when marked complete/current and blocks/counts any emitted recall before backend dispatch. This is an upper bound: schema mutation may affect prompt caching. History/source/remember remain available.", "",
                  "| Case / detected coverage | Arm | Record IDs covered / inventory rows | Correct | Recall attempts | History/source attempts | Blocked before backend | Answer | Input/cache/output | Est. cost USD |", "|---|---|---:|---:|---:|---:|---:|---|---|---:|"]
        for r in manifest["turns"]:
            usage = r.get("usage") or {}
            input_total = (usage.get("input_tokens") or 0)
            cache = usage.get("cache_read_tokens") or 0
            output = usage.get("output_tokens") or 0
            status = (r.get("coverage") or {}).get("status")
            decision = r.get("coverage_decision") or {}
            record_coverage = (f"{len(decision.get('covered_ids', []))}/{decision.get('inventory_rows')}"
                               if decision.get("inventory_rows") is not None else "not evaluated")
            answer = str(r.get('answer','')).replace('|','\\|')
            report.append(f"| {r['case']} ({status}) | {r['treatment']} | {record_coverage} | {r['correct']} | {r.get('recall_attempts', 0)} | {r.get('history_source_attempts', 0)} | {r.get('blocked_recall_attempts', 0)} | {answer} | {input_total}/{cache}/{output} | {r.get('estimated_cost_usd',0):.6f} |")
        report += ["", "## Usage totals by treatment", "", "| Arm | Turns | Input | Cache read | Cache write | Output | API calls | Estimated cost USD |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for treatment in treatments:
            turns = [r for r in manifest["turns"] if r["treatment"] == treatment]
            total = lambda key: sum(((r.get("usage") or {}).get(key) or 0) for r in turns)
            report.append(f"| {treatment} | {len(turns)} | {total('input_tokens')} | {total('cache_read_tokens')} | {total('cache_write_tokens')} | {total('output_tokens')} | {total('api_calls')} | {sum(r.get('estimated_cost_usd', 0) for r in turns):.6f} |")
        (out / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
        print(json.dumps({"run_id": run_id, "output": str(out), "turns": len(manifest["turns"])}))
        return 0
    finally:
        for home in homes.values():
            _stop_memd("B", home)
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
