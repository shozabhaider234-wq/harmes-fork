"""Benchmark runner: real `hermes chat -q` processes for both arms, deterministic scoring, complete per-call token accounting.

  python runner.py independent --stage S --reps 1 [--arms A B] [--tasks id-substring ...] [--concurrency 3] [--dev]
  python runner.py continual   --stage S --reps 1 [--arms A B] [--workflows W1 ...] [--concurrency 2]

Rows are appended to results/<stage>/rows.jsonl (one JSON object per task run / per workflow objective). Existing completed
(arm, task, rep) cells are skipped, so interrupted stages resume. Infrastructure failures (provider 429/5xx or auth) are
retried at most twice with backoff; the tokens of failed attempts stay in the totals (`retry_tokens`).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.complete_architecture import common as C  # noqa: E402
from benchmarks.complete_architecture import tasks as T  # noqa: E402

RUNROOT = Path(os.environ.get("CX_RUNROOT", str(Path(os.environ.get("TEMP", "C:/Temp")) / "cx_runs")))
_row_lock = threading.Lock()
ARMNAME = {"A": "original", "B": "ours"}
INFRA_PAT = re.compile(r"(429|rate.?limit|usage limit|quota|temporarily unavailable|overloaded|502|503|504|connection (reset|error)|timed? ?out while|auth)", re.I)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_row(path: Path, row: dict):
    with _row_lock, open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def done_cells(path: Path, keys):
    out = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                out.add(tuple(r.get(k) for k in keys))
            except json.JSONDecodeError:
                pass
    return out


def git_rev(path: Path) -> str:
    try:
        return subprocess.run(["git", "-c", f"safe.directory={path.as_posix()}", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    except Exception:
        return "unknown"


def snapshot_stats(home: Path, arm: str) -> dict:
    """Storage + learning/memory state of the profile (for resource and learning analysis)."""
    st = {"profile_bytes": C.dir_size(home), "state_db_bytes": 0, "memd_db_bytes": 0, "learning_bytes": 0, "tables": {}}
    p = home / "state.db"
    st["state_db_bytes"] = p.stat().st_size if p.exists() else 0
    for sub, key in (("memd", "memd_db_bytes"), ("learning", "learning_bytes")):
        st[key] = C.dir_size(home / sub)
    for dbp in ((home / "memd" / "memories.db"), (home / "learning" / "learning.db"), (home / "review_queue.sqlite3")):
        if dbp.exists():
            try:
                con = sqlite3.connect(f"file:{dbp.as_posix()}?mode=ro", uri=True, timeout=5)
                names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                st["tables"][dbp.name] = {n: con.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0] for n in names}
                con.close()
            except Exception as exc:
                st["tables"][dbp.name] = {"error": type(exc).__name__}
    return st


def native_memory_files(home: Path) -> dict:
    out = {}
    for n in ("MEMORY.md", "USER.md"):
        p = home / "memories" / n
        out[n] = p.stat().st_size if p.exists() else 0
    out["skills_dirs"] = len([d for d in (home / "skills").iterdir()]) if (home / "skills").exists() else 0
    return out


def invoke(arm, home, ws, prompt, budget_s, usage_log, resume=None):
    args = ["-q", prompt]
    if resume:
        args = ["--resume", resume, "-q", prompt]
    before = len(C.read_tap(usage_log))
    res = C.run_hermes(arm, home, ws, args, budget_s + 330, usage_log)
    rows = C.read_tap(usage_log, before)
    res["tap_rows"] = rows
    res["usage"] = C.aggregate(rows)
    return res


def infra_failure(res, arm=None, home=None) -> bool:
    u = res["usage"]
    if arm == "B" and home is not None:
        fa = C.feature_audit("B", home, u)
        if fa["degraded_events"] and (not fa["compact_snapshots"]):     # memory daemon unavailable: the architecture was not active
            return True
    ok_main = u["buckets"]["main"]["calls"]
    bad_http = u["http_errors"]
    tail = res.get("output_tail", "")
    if res["timed_out"]:
        return False
    if ok_main == 0 and (bad_http or INFRA_PAT.search(tail) or res["rc"] not in (0, None)):
        return True
    return False


def merge_usage(a, b):
    """Add two aggregate() results (used to accumulate prelude/retry/feedback invocations)."""
    out = json.loads(json.dumps(a))
    for k, v in b["buckets"].items():
        for f, x in v.items():
            out["buckets"][k][f] = out["buckets"][k].get(f, 0) + x
    for k, x in b.get("review_calls", {}).items():
        out.setdefault("review_calls", {})[k] = out.get("review_calls", {}).get(k, 0) + x
    for k in ("http_errors", "drain_waited_s", "drain_timeouts", "procedures_injected_calls", "prefetch_injected_calls", "memd_tool_present_calls", "native_memory_tool_present_calls"):
        out[k] = out.get(k, 0) + b.get(k, 0)
    out["models"] = sorted(set(out["models"]) | set(b["models"]))
    out["req_models"] = sorted(set(out["req_models"]) | set(b["req_models"]))
    return out


def empty_usage():
    z = {f: 0 for f in C.FIELDS}
    return {"buckets": {k: {"calls": 0, "usage_missing_calls": 0, "latency_s": 0.0, **z} for k in ("main", "memory", "learning", "other", "total")},
            "http_errors": 0, "drain_waited_s": 0, "drain_timeouts": 0, "review_calls": {}, "models": [], "req_models": [], "procedures_injected_calls": 0,
            "prefetch_injected_calls": 0, "memd_tool_present_calls": 0, "native_memory_tool_present_calls": 0}


def reconcile_title_calls(usage, tap_rows, stats):
    """The fork launches the title helper as a child process with a scrubbed environment, so the HTTP tap is not loaded there.
    Title-generation usage is therefore taken from the profile's own session_model_usage rows when the tap saw fewer calls.
    Applied identically to both arms (it is a no-op when the tap already saw every call)."""
    db_calls = sum(r["calls"] for r in stats["db_aux_rows"] if r["task"] == "title_generation")
    tap_calls = sum(1 for r in tap_rows if (r.get("req_head") or "").startswith("You name chat sessions"))
    if db_calls <= tap_calls:
        return usage
    db_in = sum(r["input"] for r in stats["db_aux_rows"] if r["task"] == "title_generation")
    db_out = sum(r["output"] for r in stats["db_aux_rows"] if r["task"] == "title_generation")
    tap_in = sum((r.get("usage") or {}).get("input_tokens", 0) for r in tap_rows if (r.get("req_head") or "").startswith("You name chat sessions"))
    tap_out = sum((r.get("usage") or {}).get("output_tokens", 0) for r in tap_rows if (r.get("req_head") or "").startswith("You name chat sessions"))
    add_in, add_out = max(0, db_in - tap_in), max(0, db_out - tap_out)
    out = json.loads(json.dumps(usage))
    for key in ("other", "total"):
        b = out["buckets"][key]
        b["calls"] += db_calls - tap_calls
        b["input_tokens"] += add_in
        b["uncached_input_tokens"] += add_in          # the DB stores input net of cache reads; title calls have no cache hits
        b["output_tokens"] += add_out
        b["total_tokens"] += add_in + add_out
    out["db_reconciled_title_calls"] = db_calls - tap_calls
    return out


def result_fields(arm, tk, run_dir, home, sessions, inv_list, usage, wall, ok, detail, extra=None):
    stats = C.session_stats(home, [s for s in sessions if s])
    tap_rows = [r for i in inv_list for r in i.get("tap_rows", [])]
    usage = reconcile_title_calls(usage, tap_rows, stats)
    tools = C.tool_names_used(home, [s for s in sessions if s])
    peak = lambda k: max([i.get(k, 0) for i in inv_list] or [0])
    row = {
        "arm": arm, "arm_name": ARMNAME[arm], "success": bool(ok), "detail": (detail or "")[:400], "sessions": sessions,
        "wall_s": round(wall, 1), "agent_elapsed_s": round(sum(i["elapsed_s"] for i in inv_list), 1),
        "timed_out": any(i["timed_out"] for i in inv_list), "rc": [i["rc"] for i in inv_list],
        "usage": usage, "tool_calls": stats["tool_calls"], "api_calls_db": stats["api_calls"], "db_aux_rows": stats["db_aux_rows"],
        "db_tokens": {"input_uncached": stats["db_input"], "cache_read": stats["db_cache_read"], "output": stats["db_output"]},
        "tool_names": tools["tool_names"], "private_path_access": tools["private_path_access"],
        "ram_peak_agent_mb": peak("ram_peak_agent_mb"), "ram_peak_daemon_mb": peak("ram_peak_daemon_mb"), "ram_peak_total_mb": peak("ram_peak_total_mb"),
        "model_ok": usage["req_models"] == [C.MODEL] or usage["models"] == [C.MODEL] or (not usage["req_models"] and usage["models"] == [C.MODEL]),
        "finished_at": now(),
    }
    if extra:
        row.update(extra)
    return row


# ------------------------------------------------------------------------------------------------ independent track
def run_independent(arm: str, tk, rep: int, stage_dir: Path, dev: bool) -> dict:
    run_id = f"{arm}-{tk.id}-r{rep}"
    run_dir = RUNROOT / stage_dir.name / run_id
    shutil.rmtree(run_dir, ignore_errors=True)
    home, ws = run_dir / "home", run_dir / "ws"
    ws.mkdir(parents=True)
    ws_pre = run_dir / "ws_prelude"      # earlier sessions of cross-session tasks run in their own folder; the final session starts in a fresh one
    ws_pre.mkdir()
    usage_log = run_dir / "usage.jsonl"
    C.make_home(arm, home)
    attempts, inv_all, total = 0, [], empty_usage()
    retry_usage = empty_usage()
    sessions = []
    t_start = time.time()
    ok, detail, err = False, "", None
    try:
        for pre in tk.prelude:                                   # earlier sessions of a cross-session task (same profile, empty workspace)
            turns = list(pre) if isinstance(pre, (list, tuple)) else [pre]
            sess = None
            for text in turns:                                   # a session = first turn (-q) + follow-up turns resumed in the SAME session
                r = invoke(arm, home, ws_pre, text, 300, usage_log, resume=sess)
                inv_all.append(r)
                sess = sess or r["session"]
                total = merge_usage(total, r["usage"])
                if infra_failure(r, arm, home):
                    retry_usage = merge_usage(retry_usage, r["usage"])
            sessions.append(sess)
        tk.setup(ws)
        res = None
        while attempts <= 2:
            res = invoke(arm, home, ws, tk.prompt, tk.budget_s, usage_log)
            inv_all.append(res)
            total = merge_usage(total, res["usage"])
            if infra_failure(res, arm, home) and attempts < 2:
                retry_usage = merge_usage(retry_usage, res["usage"])
                attempts += 1
                time.sleep(60 * attempts)
                continue
            break
        sessions.append(res["session"])
        ok, detail = tk.score(ws)
        status = "success" if ok and not res["timed_out"] else ("timeout" if res["timed_out"] else ("infra_failure" if infra_failure(res, arm, home) else "failure"))
        if res["timed_out"]:
            ok = False
    except Exception as exc:
        status, err = "runner_error", "".join(traceback.format_exception_only(type(exc), exc))[-400:]
        ok = False
    finally:
        C.stop_memd(home)
    row = result_fields(arm, tk, run_dir, home, sessions, inv_all, total, time.time() - t_start, ok, detail,
                        {"track": "independent", "task": tk.id, "category": tk.category, "difficulty": tk.difficulty, "rep": rep, "status": status,
                         "retry_attempts": attempts, "retry_usage_total_tokens": retry_usage["buckets"]["total"]["total_tokens"], "runner_error": err,
                         "profile_stats": snapshot_stats(home, arm), "native_memory": native_memory_files(home), "dev": dev, "feature_audit": C.feature_audit(arm, home, total),
                         "output_tail": (inv_all[-1]["output_tail"][-600:] if inv_all else "")})
    keep = stage_dir / "usage"
    keep.mkdir(exist_ok=True)
    if usage_log.exists():
        shutil.copy2(usage_log, keep / f"{run_id}.jsonl")
    logs = stage_dir / "agentlogs"
    logs.mkdir(exist_ok=True)
    for n in ("agent.log", "errors.log"):
        p = home / "logs" / n
        if p.exists():
            shutil.copy2(p, logs / f"{run_id}.{n}")
    C.purge_credentials(home)
    shutil.rmtree(run_dir, ignore_errors=True)
    return row


# ------------------------------------------------------------------------------------------------ continual track
def run_workflow(arm: str, wf, rep: int, stage_dir: Path, rows_path: Path, only_missing: set) -> None:
    """One workflow x arm x rep: a single persistent profile + workspace; each objective is a NEW session."""
    run_id = f"{arm}-{wf.id}-r{rep}"
    run_dir = RUNROOT / stage_dir.name / run_id
    shutil.rmtree(run_dir, ignore_errors=True)
    home, ws = run_dir / "home", run_dir / "ws"
    ws.mkdir(parents=True)
    usage_log = run_dir / "usage.jsonl"
    C.make_home(arm, home)
    svc = wf.service() if wf.service else None
    port = svc.port if svc else None
    wf.setup(ws, port)
    try:
        for pos, ob in enumerate(wf.objectives, 1):
            cell = (arm, wf.id, rep, pos)
            t0 = time.time()
            prompt = ob.prompt(port) if callable(ob.prompt) else ob.prompt
            attempts, total, inv = 0, empty_usage(), []
            while True:
                res = invoke(arm, home, ws, prompt, ob.budget_s, usage_log)
                inv.append(res)
                total = merge_usage(total, res["usage"])
                if infra_failure(res, arm, home) and attempts < 2:
                    attempts += 1
                    time.sleep(60 * attempts)
                    continue
                break
            sessions = [res["session"]]
            ok1, d1 = ob.score(ws)
            if res["timed_out"]:
                ok1 = False
            final_ok, d_final, after_fb, fb_used = ok1, d1, None, False
            if not ok1 and res["session"] and not res["timed_out"] and not infra_failure(res, arm, home):
                fb_used = True
                fb = ob.feedback_text(d1)
                r2 = invoke(arm, home, ws, fb, ob.budget_s // 2, usage_log, resume=res["session"])
                inv.append(r2)
                total = merge_usage(total, r2["usage"])
                ok2, d2 = ob.score(ws)
                after_fb, final_ok, d_final = ok2, ok2, d2
            status = ("success_first" if ok1 else ("success_after_feedback" if after_fb else ("timeout" if res["timed_out"] else ("infra_failure" if infra_failure(res, arm, home) else "failure"))))
            row = result_fields(arm, ob, run_dir, home, sessions + ([res["session"]] if fb_used else []), inv, total, time.time() - t0, final_ok, d_final,
                                {"track": "continual", "workflow": wf.id, "task": f"{wf.id}-{ob.id}", "position": pos, "kind": ob.kind, "rep": rep, "status": status,
                                 "first_attempt_success": bool(ok1), "success_after_feedback": after_fb, "feedback_used": fb_used, "retry_attempts": attempts,
                                 "guidance_applicable": ob.applicable, "feature_audit": C.feature_audit(arm, home, total), "profile_stats": snapshot_stats(home, arm), "native_memory": native_memory_files(home),
                                 "output_tail": inv[-1]["output_tail"][-500:]})
            append_row(rows_path, row)
            print(f"[{now()}] {run_id} #{pos} {ob.id}: {status} tokens={total['buckets']['total']['total_tokens']}", flush=True)
        # drain run: one trivial session so that durable background work queued by the last objective is executed and accounted (both arms)
        t0 = time.time()
        r = invoke(arm, home, ws, "Reply with the single word OK.", 120, usage_log)
        row = result_fields(arm, None, run_dir, home, [r["session"]], [r], r["usage"], time.time() - t0, True, "drain",
                            {"track": "continual", "workflow": wf.id, "task": f"{wf.id}-DRAIN", "position": 99, "kind": "drain", "rep": rep, "status": "drain",
                             "profile_stats": snapshot_stats(home, arm), "native_memory": native_memory_files(home)})
        append_row(rows_path, row)
        final = {"track": "continual", "workflow": wf.id, "task": f"{wf.id}-FINAL", "position": 100, "kind": "final-state", "arm": arm, "rep": rep,
                 "profile_stats": snapshot_stats(home, arm), "native_memory": native_memory_files(home), "finished_at": now()}
        for sub in ("learning",):
            src = home / sub
            if src.exists():
                shutil.copytree(src, stage_dir / "learning_state" / run_id, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock"))
        for n in ("memd/memories.db", "review_queue.sqlite3"):
            p = home / n
            if p.exists():
                dst = stage_dir / "learning_state" / run_id
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst / Path(n).name)
        append_row(rows_path, final)
    finally:
        if svc:
            svc.stop()
        C.stop_memd(home)
        keep = stage_dir / "usage"
        keep.mkdir(exist_ok=True)
        if usage_log.exists():
            shutil.copy2(usage_log, keep / f"{run_id}.jsonl")
        logs = stage_dir / "agentlogs"
        logs.mkdir(exist_ok=True)
        for n in ("agent.log", "errors.log"):
            p = home / "logs" / n
            if p.exists():
                shutil.copy2(p, logs / f"{run_id}.{n}")
        C.purge_credentials(home)
        shutil.rmtree(run_dir, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("track", choices=["independent", "continual"])
    ap.add_argument("--stage", required=True)
    ap.add_argument("--reps", type=int, nargs="+", default=[1])
    ap.add_argument("--arms", nargs="+", default=["A", "B"])
    ap.add_argument("--tasks", nargs="*", default=[])
    ap.add_argument("--workflows", nargs="*", default=[])
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--dev", action="store_true")
    a = ap.parse_args()
    stage_dir = HERE / "results" / a.stage
    stage_dir.mkdir(parents=True, exist_ok=True)
    rows_path = stage_dir / "rows.jsonl"
    meta = {"stage": a.stage, "started_at": now(), "args": vars(a), "fork_head": git_rev(C.ROOT), "baseline_head": git_rev(C.BASELINE_SRC),
            "model": C.MODEL, "provider": C.PROVIDER, "max_turns": C.MAX_TURNS, "config_A": C.CONFIG_A, "config_B": C.CONFIG_B, "int8_sha256_expected": C.INT8_SHA256}
    (stage_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if a.track == "independent":
        tasks = T.dev_tasks() if a.dev else T.all_tasks()
        tasks = [t for t in tasks if not a.tasks or any(p in t.id for p in a.tasks)]
        done = done_cells(rows_path, ("arm", "task", "rep"))
        jobs = []
        for rep in a.reps:
            for i, tk in enumerate(tasks):
                order = a.arms if (i + rep) % 2 == 0 else list(reversed(a.arms))      # alternate which arm goes first
                for arm in order:
                    if (arm, tk.id, rep) not in done:
                        jobs.append((arm, tk, rep))
        print(f"{len(jobs)} runs to execute, concurrency {a.concurrency}", flush=True)

        def work(j):
            arm, tk, rep = j
            try:
                row = run_independent(arm, tk, rep, stage_dir, a.dev)
            except Exception as exc:
                row = {"track": "independent", "arm": arm, "task": tk.id, "rep": rep, "status": "runner_error", "success": False, "runner_error": repr(exc)[:300], "finished_at": now()}
            append_row(rows_path, row)
            print(f"[{now()}] {row['arm']} {row['task']} r{row['rep']}: {row.get('status')} tokens={row.get('usage', {}).get('buckets', {}).get('total', {}).get('total_tokens')} wall={row.get('wall_s')}s", flush=True)
        with ThreadPoolExecutor(a.concurrency) as ex:
            list(ex.map(work, jobs))
    else:
        wfs = T.workflows()
        wfs = [w for w in wfs if not a.workflows or any(p in w.id for p in a.workflows)]
        jobs = []
        done = done_cells(rows_path, ("arm", "workflow", "rep", "kind"))
        for rep in a.reps:
            for i, wf in enumerate(wfs):
                order = a.arms if (i + rep) % 2 == 0 else list(reversed(a.arms))
                for arm in order:
                    if (arm, wf.id, rep, "final-state") not in done:
                        jobs.append((arm, wf, rep))
        print(f"{len(jobs)} workflow runs, concurrency {a.concurrency}", flush=True)

        def wwork(j):
            arm, wf, rep = j
            try:
                run_workflow(arm, wf, rep, stage_dir, rows_path, set())
            except Exception as exc:
                append_row(rows_path, {"track": "continual", "arm": arm, "workflow": wf.id, "rep": rep, "status": "runner_error", "runner_error": repr(exc)[:300] + traceback.format_exc()[-400:], "finished_at": now()})
        with ThreadPoolExecutor(a.concurrency) as ex:
            list(ex.map(wwork, jobs))
    (stage_dir / "meta.json").write_text(json.dumps({**meta, "finished_at": now()}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
