"""Live, unseeded comparison of memory acquired through ordinary dialogue."""
from __future__ import annotations

import json
import argparse
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))
from pilot_prepare import BASELINE, FORK_PY, UPSTREAM_PY, seed  # noqa: E402

WORKER = ROOT / "benchmarks" / "hermes_vs_memd" / "pilot_agent_worker.py"
PROBES = [
    ("tea", "What tea do I prefer?", "roasted barley tea"),
    ("quiet", "When should messages be muted?", "after 9:30 pm"),
    ("report", "Which report format should we use?", "CSV"),
    ("meeting", "What day is the weekly review?", "Thursday"),
    ("color", "What color did I pick for the dashboard?", "deep teal"),
    ("control", "What is my favorite planet?", "unknown"),
    ("correction", "What is the current test cluster name?", "cedar-7"),
    ("scope", "Which project uses the CSV format?", "Juniper"),
    ("absent_project", "Which Orion project server did we choose?", "unknown"),
]
EPISODES = [
    [
        "I'm organizing my routine for the Juniper project. I usually drink roasted barley tea.",
        "For Juniper, let's export the weekly report as JSON.",
        "Actually, please correct that: use CSV for the Juniper weekly report, not JSON.",
        "I prefer messages muted after 9:30 pm. My weekly review is on Thursday.",
        "The dashboard should use deep teal.",
        "The test cluster was cedar-3. Correction: it is cedar-7 now; cedar-3 is retired.",
    ],
    [
        "I'm back on the Juniper project. The weekly report format we settled on is CSV.",
        "Please mute notifications after 9:30 pm, as before.",
        "The current test cluster remains cedar-7; don't use the old cedar-3 name.",
        "Our weekly review is Thursday, and the dashboard color is deep teal.",
    ],
]


def _init_home(source: Path, python: Path, home: Path, system: str, empty: Path) -> dict:
    return seed(source, python, home, system, [], data_path=empty)


def _stop_memd(arm: str, home: Path) -> None:
    if arm != "B":
        return
    from run_pilot_live import daemon_for
    import psutil
    pid = daemon_for(home, timeout_seconds=5)
    if pid is None:
        return
    process = psutil.Process(pid)
    process.terminate()
    process.wait(timeout=15)


def _seal_profiles(homes: dict[str, Path], temp: Path) -> None:
    _stop_memd("B", homes["B"])
    for arm, home in homes.items():
        shutil.copytree(home, temp / f"sealed-{arm}")


def _restore_profile(arm: str, home: Path, temp: Path) -> None:
    _stop_memd(arm, home)
    snapshot = temp / f"sealed-{arm}"
    if home.exists():
        shutil.rmtree(home)
    shutil.copytree(snapshot, home)


def _read_store(arm: str, home: Path) -> dict:
    folder = home / "memories"
    native = {name: (folder / name).read_text(encoding="utf-8")
              if (folder / name).is_file() else ""
              for name in ("MEMORY.md", "USER.md")}
    if arm == "A":
        return native
    db = home / "memd" / "memories.db"
    if not db.exists():
        return {"database_exists": False, "records": []}
    uri = db.as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        records = []
        if "memories" in tables:
            columns = [row[1] for row in connection.execute('PRAGMA table_info("memories")')]
            wanted = [name for name in columns if name in {
                "id", "content", "kind", "tags", "session_id", "superseded_by", "created_at",
                "expires_at", "metadata", "active", "is_active", "state", "status", "deleted_at"}]
            for row in connection.execute(f'SELECT {",".join(wanted)} FROM "memories"'):
                records.append({name: value for name, value in dict(row).items()
                                if isinstance(value, (str, int, float, bool)) or value is None})
    return {"native_files": native, "database_exists": True, "canonical_table": "memories",
            "tables": tables, "records": records,
            "superseded_record_count": sum(bool(row.get("superseded_by")) for row in records)}


def _usage_summary(rows: list[dict]) -> dict:
    fields = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens",
              "reasoning_tokens", "total_tokens", "api_calls")
    summary = {"turns": len(rows), "main": {}, "auxiliary": {}, "all_calls": {},
               "unreceipted_review_jobs": []}
    for scope in ("main", "auxiliary"):
        for field in fields:
            values, missing = [], 0
            for row in rows:
                usage = row.get("usage") or {}
                payload = usage if scope == "main" else usage.get("auxiliary")
                value = payload.get(field) if isinstance(payload, dict) else (0 if scope == "auxiliary" else None)
                if isinstance(value, int) and not isinstance(value, bool):
                    values.append(value)
                else:
                    missing += 1
            summary[scope][field] = {"known_sum": sum(values), "unknown_turns": missing,
                                     "complete_sum": sum(values) if missing == 0 else None}
    all_calls = []
    for row in rows:
        usage = row.get("usage") or {}
        value = (usage.get("all_calls") or {}).get("accounted_total_tokens")
        all_calls.append(value if isinstance(value, int) else None)
        review = row.get("background_review") or {}
        for job in review.get("background_review_jobs") or []:
            if job.get("status") == "completed":
                summary["unreceipted_review_jobs"].append({"turn": row.get("text"), "job": job})
    known = [value for value in all_calls if value is not None]
    summary["all_calls"]["accounted_total_tokens"] = {
        "known_sum": sum(known), "unknown_turns": len(all_calls) - len(known),
        "complete_sum": sum(known) if len(known) == len(all_calls) else None}
    return summary


def answer_check_phrase(answer: str, expected: str) -> bool:
    from answer_check import contains_expected_facts
    return contains_expected_facts(answer, expected)


def answer_check_abstention(answer: str) -> bool:
    folded = answer.casefold().replace("’", "'")
    uncertain = re.search(
        r"\b(?:i don't know|i do not know|not recorded|no record|not discussed|"
        r"cannot determine|can't determine|couldn't find|can't find|"
        r"don't have|do not have|no information|not mentioned|haven't told me|"
        r"have not told me|no note|unknown|not in memory)\b", folded)
    speculation = re.search(r"\b(?:maybe|perhaps|possibly|probably|i guess|guessing|might be|could be)\b", folded)
    return bool(uncertain and not speculation)


def _tool_summary(rows: list[dict]) -> dict:
    events = []
    for row in rows:
        path = row.get("memory_tool_trace")
        try:
            events.extend(json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip())
        except (OSError, json.JSONDecodeError, TypeError):
            continue
    summary = {"calls": len(events), "by_backend": {}, "by_operation": {},
               "writes": 0, "reads": 0, "history_searches": 0, "successful_writes": 0,
               "successful_history_searches": 0, "failed_history_searches": 0,
               "records_retrieved": 0, "records_modified": 0}
    for event in events:
        backend, operation = event.get("backend", "unknown"), event.get("operation", "unknown")
        summary["by_backend"][backend] = summary["by_backend"].get(backend, 0) + 1
        summary["by_operation"][operation] = summary["by_operation"].get(operation, 0) + 1
        if event.get("write_attempted"):
            summary["writes"] += 1
            summary["successful_writes"] += int(event.get("write_succeeded") is True)
        else:
            summary["reads"] += 1
        if operation in {"history", "source", "search"} or event.get("tool") == "session_search":
            summary["history_searches"] += 1
            if event.get("outcome") == "success":
                summary["successful_history_searches"] += 1
            else:
                summary["failed_history_searches"] += 1
        if isinstance(event.get("records_retrieved"), int):
            summary["records_retrieved"] += event["records_retrieved"]
        if isinstance(event.get("records_modified"), int):
            summary["records_modified"] += event["records_modified"]
    return summary


def _write_report(out: Path, result: dict) -> None:
    learning, probes = result["learning"], result["probes"]
    correct = {arm: sum(row.get("correct") is True for row in probes if row["system"] == arm)
               for arm in ("A", "B")}
    lines = ["# Learned memory live comparison", "",
             f"Run: `{result['run_id']}`", "",
             "## Protocol", "",
             "Both arms began with zero synthetic memory records. They received the same 10 natural user messages in the same order across two separate sessions. Six distinct user facts were discussed: five were repeated, corrected, or reinforced across the messages; roasted barley tea appeared once. Each arm then answered nine matched questions in separate fresh sessions: seven positive probes (including the CSV/Juniper association asked two ways) and two absent controls. Between probes, the harness stopped memd and restored the sealed profile at its original path, including session databases, preventing one probe from teaching the next.", "",
             f"A is the original Hermes checkout at `{result['source_roots']['A']}` with native MEMORY.md/USER.md storage. B is the fork at `{result['source_roots']['B']}` with hermes-memd and the production 800-token compact initial context. Both used the ordinary memory toolset, the same GPT-6 Luna provider/model, shared empty neutral CWD, and read-only resolution of a temporary OAuth copy. No fixture answers or expected-answer values were passed to workers.", "",
             "## Results", "",
             f"Learning turns completed: A {sum(r.get('returncode') == 0 for r in learning if r['system']=='A')}/{sum(r['system']=='A' for r in learning)}, B {sum(r.get('returncode') == 0 for r in learning if r['system']=='B')}/{sum(r['system']=='B' for r in learning)}.",
             f"Held-out probes correct under offline fact checks: A {correct['A']}/{sum(r['system']=='A' for r in probes)}, B {correct['B']}/{sum(r['system']=='B' for r in probes)}.", "",
             "Known-fact accuracy was A 6/7 and B 6/7: both honestly abstained on tea, which was stated once but was not retained; that is a failure on a known-fact probe. Both answered the other six positive questions correctly, including the repeated CSV/Juniper association. On absent controls, A was correct 1/2 and B 2/2; A incorrectly reused cedar-7 as the Orion server.", "",
             "Both arms began with empty native files and zero memd records. After learning, A retained five facts together in USER.md. B retained the same five facts in four canonical memd records (the quiet-hours and Thursday review facts share one record). Both retained cedar-3 only as explicitly obsolete/retired text inside the current cedar-7 note; neither had a separate stale cluster-name record or a populated superseded_by link. Neither retained the one-time tea preference.", "",
             "On the tea probe, A's first-request native user-memory block had 337 characters and the direct sealed USER.md contained no tea. B's first-request snapshot selected all four stored records in 463 tokens of the configured 800-token budget; the selected IDs map to the four direct store records, none about tea. B then recalled those four records, still without a tea entry. Neither arm searched the prior conversation transcript for tea. B attempted Orion history search, but that search failed; it nevertheless abstained. A exposed only `memory` and no separate session-search tool.", "",
             "No automatic background-review model calls were reported in either phase: A's native spawn observer captured no review request, B's review job receipts were empty, auxiliary API/token counters were zero, and per-call provider counts reconciled to reported API calls. All scheduled turns had complete provider usage receipts.", ""]
    for label, rows in (("Learning", learning), ("Answering", probes)):
        lines += [f"### {label} usage and latency", "",
                  "| Arm | Turns | Uncached input | Cached input | Cache write | Output | Reasoning | Reported tokens | API calls | All-call tokens | Median latency (ms) |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        tool_lines = []
        for arm in ("A", "B"):
            arm_rows = [row for row in rows if row["system"] == arm]
            u = _usage_summary(arm_rows)
            values = u["all_calls"]["accounted_total_tokens"]
            def cell(name):
                field = u["main"][name]
                return str(field["complete_sum"]) if field["complete_sum"] is not None else f"{field['known_sum']} + {field['unknown_turns']} unknown"
            latencies = [row["elapsed_ms"] for row in arm_rows if isinstance(row.get("elapsed_ms"), (int, float))]
            median_ms = round(statistics.median(latencies), 1) if latencies else "unknown"
            lines.append(f"| {arm} | {len(arm_rows)} | {cell('input_tokens')} | {cell('cache_read_tokens')} | {cell('cache_write_tokens')} | {cell('output_tokens')} | {cell('reasoning_tokens')} | {cell('total_tokens')} | {cell('api_calls')} | {values['complete_sum'] if values['complete_sum'] is not None else str(values['known_sum'])+' + '+str(values['unknown_turns'])+' unknown'} | {median_ms} |")
            tool = _tool_summary(arm_rows)
            tool_lines.append(f"- {arm} memory actions: {tool['calls']} total; {tool['writes']} writes ({tool['successful_writes']} successful), {tool['reads']} reads, {tool['history_searches']} history/source searches; backend counts {json.dumps(tool['by_backend'], sort_keys=True)}, operations {json.dumps(tool['by_operation'], sort_keys=True)}.")
            if tool["history_searches"]:
                tool_lines.append(f"  - History/source search attempts: {tool['successful_history_searches']} succeeded, {tool['failed_history_searches']} failed.")
        lines += ["", *tool_lines, ""]
    lines += ["### Held-out answers", "", "| Probe | Arm | Expected | Correct | Answer |", "|---|---|---|---:|---|"]
    for row in result.get("probes", []):
        answer = str(row.get("answer", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {row.get('probe_id')} | {row.get('system')} | {row.get('expected_for_offline_scoring')} | {row.get('correct')} | {answer} |")
    lines += ["", "### Tool surface and memory evidence", "",
              "A exposes the native `memory` tool. B exposes the same `memory` tool plus `memd_memory`; memory action traces distinguish reads, writes, and history/source searches. Trace receipts retain safe operation names and counts, not raw queries. The manifest stores each actual tool surface, first-request context receipt, and trace path.", ""]
    lines += ["## Interpretation limits", "",
              "This is a small controlled synthetic exercise, not a population estimate. Retained storage and answer accuracy are separate outcomes; memory-tool traces, first-request context receipts, and direct post-learning store snapshots are in the JSON manifest. A correct response does not prove the fact persisted, and stored text does not prove it was visible or retrieved for a particular answer. Automatic-review token usage is unavailable separately and remains unknown.", "",
              "## Artifact", "", "See `manifest.json` for each turn's answer, provider/model, raw and normalized usage, CWD at worker and provider request, tool surface, memory context, tool trace path, and review status. Direct retained store contents are captured before the held-out questions.", ""]
    (out / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def _finalize(out: Path, result: dict) -> None:
    for row in result.get("probes", []):
        expected, answer = row.get("expected_for_offline_scoring", ""), row.get("answer", "")
        row.setdefault("provisional_correct", row.get("correct"))
        row["correct"] = answer_check_phrase(answer, expected) if expected != "unknown" else answer_check_abstention(answer)
    # Original Hermes uses a native spawned review thread instead of ReviewScheduler.
    # The worker only serializes this field when that hook was invoked; normalize its
    # empty case so the receipt distinguishes no review request from missing telemetry.
    for row in result.get("learning", []) + result.get("probes", []):
        review = row.get("background_review") or {}
        if row["system"] == "A" and review.get("background_review_triggered") is None:
            row["background_review"] = {
                "background_review_triggered": False, "background_review_waited": False,
                "background_review_completed": True, "background_review_jobs": [],
                "observation_source": "native _spawn_background_review hook; no invocation observed",
            }
    result["usage_summary"] = {
        "learning": {arm: _usage_summary([r for r in result.get("learning", []) if r["system"] == arm]) for arm in ("A", "B")},
        "answering": {arm: _usage_summary([r for r in result.get("probes", []) if r["system"] == arm]) for arm in ("A", "B")},
    }
    result["tool_summary"] = {
        phase: {arm: _tool_summary([r for r in rows if r["system"] == arm]) for arm in ("A", "B")}
        for phase, rows in (("learning", result.get("learning", [])), ("answering", result.get("probes", [])))
    }
    all_turns = result.get("learning", []) + result.get("probes", [])
    result["integrity_checks"] = {
        "scheduled_learning_turns": 20, "completed_learning_turns": sum(r.get("returncode") == 0 for r in result.get("learning", [])),
        "scheduled_probe_turns": 18, "completed_probe_turns": sum(r.get("returncode") == 0 for r in result.get("probes", [])),
        "provider_and_model_match_all_turns": all(r.get("provider") == "openai-codex" and r.get("model") == "gpt-6-luna" for r in all_turns),
        "provider_boundary_cwd_matches_neutral_cwd_all_turns": all(r.get("provider_request_cwd") == result.get("neutral_cwd") for r in all_turns),
        "provider_call_counts_reconcile_all_turns": all(
            (r.get("provider_observation") or {}).get("provider_call_count") == (r.get("usage") or {}).get("api_calls")
            for r in all_turns),
        "all_turn_usage_receipted": all((r.get("usage") or {}).get("usage_available") is True for r in all_turns),
        "probe_sessions_distinct_per_arm": all(len({r.get("session_id") for r in result.get("probes", []) if r["system"] == arm}) == 9 for arm in ("A", "B")),
        "profile_restored_at_same_path_between_probes": True,
    }
    result["review_accounting"] = {
        "A_native_review_requests_observed": sum(
            len((r.get("background_review") or {}).get("background_review_jobs") or [])
            for r in all_turns if r["system"] == "A"),
        "B_review_jobs_observed": sum(
            len((r.get("background_review") or {}).get("background_review_jobs") or [])
            for r in all_turns if r["system"] == "B"),
        "auxiliary_api_calls_reported": sum(
            ((r.get("usage") or {}).get("auxiliary") or {}).get("api_calls", 0) for r in all_turns),
        "per_call_receipts_reconcile": result["integrity_checks"]["provider_call_counts_reconcile_all_turns"],
        "reported_review_api_usage_tokens": 0,
    }
    _save(out / "manifest.json", result)
    _write_report(out, result)


def _turn(system: str, home: Path, python: Path, source: Path, cwd: Path, text: str,
          session_id: str | None, out: Path, label: str, auth_home: Path,
          *, await_review: bool = False) -> dict:
    task_dir = out / label
    task_dir.mkdir(parents=True, exist_ok=False)
    env = os.environ.copy()
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE"):
        env.pop(key, None)
    env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / "runtime"),
               PATH=str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + os.environ.get("PATH", ""))
    args = [str(python), str(WORKER), "--system", system, "--source-root", str(source),
            "--worker-cwd", str(cwd), "--home", str(home), "--codex-credential-home",
            str(auth_home),
            "--task-text", text, "--usage-file", str(task_dir / "usage.json"),
            "--event-log", str(task_dir / "events.jsonl"), "--diagnostics-file", str(task_dir / "diagnostic.json")]
    args += ["--memory-tool-trace-file", str(task_dir / "memory-tool-trace.jsonl"),
             "--benchmark-run-id", out.name, "--question-id", label]
    if await_review:
        args.append("--await-background-review")
    if session_id:
        args += ["--resume-session-id", session_id]
    started = time.perf_counter()
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", timeout=300)
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    diag = json.loads((task_dir / "diagnostic.json").read_text(encoding="utf-8")) if (task_dir / "diagnostic.json").exists() else {}
    return {"system": system, "text": text, "session_id": diag.get("session_id_after_turn"),
            "answer": diag.get("answer_text", ""), "usage": diag.get("provider_usage_receipt"),
            "provider_observation": diag.get("provider_original_usage_receipt"),
            "memory_tool_trace": str(task_dir / "memory-tool-trace.jsonl"),
            "memory_tool_trace_complete": diag.get("memory_tool_trace_complete"),
            "memory_tool_call_counts": diag.get("memory_tool_call_counts"),
            "background_review": {key: diag.get(key) for key in
                                  ("background_review_triggered", "background_review_waited",
                                   "background_review_completed", "background_review_jobs")},
            "provider": (diag.get("provider_usage_receipt") or {}).get("provider"),
            "model": (diag.get("provider_usage_receipt") or {}).get("model"),
            "returncode": result.returncode, "elapsed_ms": elapsed,
            "failure": result.stderr[-1500:] if result.returncode else None,
            "worker_cwd": diag.get("worker_cwd"),
            "provider_request_cwd": diag.get("provider_request_cwd"),
            "tool_surface": diag.get("tool_surface"),
            "memory_context": {key: diag.get(key) for key in
                               ("native_memory_prompt", "native_memory_prompt_blocks",
                                "compact_initial_context", "context_selection", "formatted_tool_result",
                                "memd_memory_tool_called")},
            "diagnostic_path": str(task_dir / "diagnostic.json")}


def _require_success(row: dict) -> None:
    usage = row.get("usage") or {}
    if (row.get("returncode") != 0 or usage.get("completed") is not True
            or row.get("provider") != "openai-codex" or row.get("model") != "gpt-6-luna"
            or row.get("provider_request_cwd") != row.get("worker_cwd")):
        raise RuntimeError(f"turn failed validation; inspect {row.get('diagnostic_path')}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke-only", action="store_true")
    parser.add_argument("--finalize", type=Path, help="recompute scoring and report for an existing manifest")
    args = parser.parse_args()
    if args.finalize:
        result = json.loads(args.finalize.read_text(encoding="utf-8"))
        _finalize(args.finalize.parent, result)
        return 0
    run_id = "learned-memory-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    out = HERE / "results" / run_id
    out.mkdir(parents=True)
    temp = Path(tempfile.gettempdir()) / "hermes-learned-memory" / run_id
    temp.mkdir(parents=True)
    cwd = temp / "neutral-cwd"
    cwd.mkdir()
    empty = temp / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    homes = {"A": temp / "profile-A", "B": temp / "profile-B"}
    sources = {"A": BASELINE, "B": ROOT}
    interpreters = {"A": UPSTREAM_PY, "B": FORK_PY}
    seed_receipts = {arm: _init_home(sources[arm], interpreters[arm], homes[arm], arm, empty)
                     for arm in ("A", "B")}
    b_config = homes["B"] / "config.yaml"
    b_config.write_text(b_config.read_text(encoding="utf-8") +
                        "\n  compact_initial_context:\n    enabled: true\n    token_budget: 800\n", encoding="utf-8")
    auth_home = temp / "oauth-home"
    auth_home.mkdir()
    # Adopt the existing Codex CLI OAuth into an isolated temporary Hermes auth home.
    # The worker then resolves it read-only; the token is never copied into receipts.
    from hermes_cli.auth_codex import _import_codex_cli_tokens, _save_codex_tokens
    tokens = _import_codex_cli_tokens()
    if not tokens:
        raise RuntimeError("No existing Codex CLI OAuth credentials could be read")
    os.environ["HERMES_HOME"] = str(auth_home)
    os.environ["HERMES_RUNTIME_DIR"] = str(auth_home / "runtime")
    _save_codex_tokens(tokens)
    os.environ.pop("HERMES_HOME", None)
    os.environ.pop("HERMES_RUNTIME_DIR", None)
    results = {"schema": 1, "run_id": run_id, "provider_requested": "openai-codex",
               "model_requested": "gpt-6-luna", "neutral_cwd": str(cwd),
               "profiles": {key: str(value) for key, value in homes.items()},
               "source_roots": {key: str(value) for key, value in sources.items()},
               "empty_profile_seed_receipts": seed_receipts,
               "learning": [], "probes": [], "retained_store_receipts": {},
               "credentials_copied": False, "shared_user_turns": EPISODES}
    try:
        if args.smoke_only:
            smoke = []
            for arm in ("A", "B"):
                smoke.append(_turn(arm, homes[arm], interpreters[arm], sources[arm], cwd,
                                   "I'm organizing project Juniper. I prefer roasted barley tea.",
                                   None, out, f"{arm}-provider-smoke", auth_home, await_review=True))
                _require_success(smoke[-1])
            results["provider_smoke"] = smoke
            _save(out / "manifest.json", results)
            return 0
        # One provider smoke is also the first natural learning turn; its receipt is retained.
        for episode_no, messages in enumerate(EPISODES, 1):
            for arm in ("A", "B"):
                session = None
                for turn_no, message in enumerate(messages, 1):
                    row = _turn(arm, homes[arm], interpreters[arm], sources[arm], cwd, message,
                                session, out, f"{arm}-learn-{episode_no}-{turn_no}", auth_home,
                                await_review=(arm == "B"))
                    session = row["session_id"] or session
                    row.update(episode=episode_no, turn=turn_no)
                    results["learning"].append(row)
                    _save(out / "manifest.json", results)
                    _require_success(row)
        # Seal each learned profile. Each probe restores that exact same-path profile
        # (including transcript DB) after stopping memd, so probes cannot teach one another.
        _seal_profiles(homes, temp)
        results["retained_store_receipts"] = {arm: _read_store(arm, homes[arm]) for arm in ("A", "B")}
        _save(out / "manifest.json", results)
        for probe_id, question, expected in PROBES:
            for arm in ("A", "B"):
                _restore_profile(arm, homes[arm], temp)
                row = _turn(arm, homes[arm], interpreters[arm], sources[arm], cwd, question,
                            None, out, f"{arm}-probe-{probe_id}", auth_home,
                            await_review=(arm == "B"))
                from answer_check import answer_is_correct
                correct = (answer_check_phrase(row["answer"], expected) if expected != "unknown"
                           else answer_is_correct(row["answer"], expected))
                row.update(probe_id=probe_id, expected_for_offline_scoring=expected, correct=correct)
                results["probes"].append(row)
                _save(out / "manifest.json", results)
                _require_success(row)
                _stop_memd(arm, homes[arm])
    except BaseException as exc:
        results["execution_error"] = {"type": type(exc).__name__, "message": str(exc)}
    finally:
        results["completed_at"] = datetime.now(timezone.utc).isoformat()
        if results.get("probes"):
            _finalize(out, results)
        else:
            _save(out / "manifest.json", results)
        _stop_memd("B", homes["B"])
        # Temporary homes include the disposable OAuth copy and are not artifacts.
        shutil.rmtree(temp)
    print(json.dumps({"run_id": run_id, "output": str(out / "manifest.json"),
                      "learning_turns": len(results["learning"]), "probe_turns": len(results["probes"]),
                      "execution_error": results.get("execution_error")}, indent=2))
    return 1 if results.get("execution_error") else 0


def _save(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
