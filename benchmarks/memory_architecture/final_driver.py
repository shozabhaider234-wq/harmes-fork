"""Run the final comparison to completion, detached from any terminal session: for each repetition, the three suites concurrently; a stage that stops
early (provider limit, crash) is restarted after a pause and resumes from its completed rows. Orchestration only: every run is the frozen runner.
Usage (detached): python -m benchmarks.memory_architecture.final_driver"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RES = HERE / "results"
SUITES = {"static": (["--set", "final"], 4), "a2": ([], 2), "arena": ([], 2)}
MAX_RESTARTS = 60            # with a 15 minute pause: a provider usage window of many hours is waited out
PAUSE_S = 900


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] {msg}", flush=True)


def count(suite, rep):
    f = RES / f"final-{suite}-r{rep}" / "rows.jsonl"
    if not f.exists():
        return 0
    rows = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    if suite == "static":
        return sum(r.get("phase") == "eval" for r in rows)
    if suite == "a2":
        return sum(r.get("phase") == "a2-eval" for r in rows)
    return sum(r.get("kind") == "final-state" for r in rows)


TARGET = {"static": 96, "a2": 12, "arena": 8}


def running(suite, rep):
    """A runner for this stage that is already alive (for example one started by an earlier driver)."""
    stage = f"final-{suite}-r{rep}"
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            c = p.info["cmdline"] or []
            if "benchmarks.memory_architecture.runner" in c and stage in c:
                return True
        except psutil.Error:
            pass
    return False


def stop_orphans(suite, rep):
    """With no runner alive for a stage, any daemon or agent left under its run directory is an orphan that keeps files locked."""
    key = f"ma_runs\\final-{suite}-r{rep}\\"
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() in ("memd.exe", "hermes.exe", "python.exe") and key in p.environ().get("HERMES_HOME", "") + " ".join(p.cmdline()):
                log(f"stopping orphan {p.info['name']} {p.pid} of {suite} r{rep}")
                p.kill()
        except (psutil.Error, OSError):
            pass


def requeue_contaminated(rep):
    """An arena workflow that finished with an objective lost to infrastructure is re-run whole (the harness policy for partial workflows);
    its rows are kept in rows-discarded.jsonl so the tokens stay accounted."""
    f = RES / f"final-arena-r{rep}" / "rows.jsonl"
    if not f.exists():
        return
    lines = [l for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [json.loads(l) for l in lines]
    done = {(r["arm"], r["workflow"]) for r in rows if r.get("kind") == "final-state"}
    bad = {(r["arm"], r["workflow"]) for r in rows if r.get("status") == "infra_failure"} & done
    if not bad:
        return
    drop = [l for l, r in zip(lines, rows) if (r.get("arm"), r.get("workflow")) in bad]
    with open(f.parent / "rows-discarded.jsonl", "a", encoding="utf-8") as fh:
        fh.write("\n".join(drop) + "\n")
    f.write_text("".join(l + "\n" for l, r in zip(lines, rows) if (r.get("arm"), r.get("workflow")) not in bad), encoding="utf-8")
    log(f"r{rep} requeued arena workflows hit by infrastructure failures: {sorted(bad)}")


def start(suite, rep, attempt):
    extra, conc = SUITES[suite]
    out = open(RES / f"final-{suite}-r{rep}.{int(time.time())}.log", "w", encoding="utf-8")
    cmd = [sys.executable, "-m", "benchmarks.memory_architecture.runner", suite, *extra, "--reps", str(rep), "--concurrency", str(conc), "--stage", f"final-{suite}-r{rep}"]
    return subprocess.Popen(cmd, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)


def main():
    for rep in (1, 2, 3):
        attempts = {s: 0 for s in SUITES}
        procs = {}
        while True:
            if not running("arena", rep):
                requeue_contaminated(rep)
            pending = [s for s in SUITES if count(s, rep) < TARGET[s] or running(s, rep)]
            if not pending:
                break
            for s in pending:
                if running(s, rep):
                    continue
                if s not in procs or procs[s].poll() is not None:
                    if attempts[s] >= MAX_RESTARTS:
                        continue
                    if attempts[s]:
                        log(f"r{rep} {s} incomplete ({count(s, rep)}/{TARGET[s]}); restart {attempts[s]} after a pause")
                        time.sleep(PAUSE_S)
                    stop_orphans(s, rep)
                    attempts[s] += 1
                    procs[s] = start(s, rep, attempts[s])
                    log(f"r{rep} {s} started pid {procs[s].pid} ({count(s, rep)}/{TARGET[s]})")
            if all(attempts[s] >= MAX_RESTARTS and not running(s, rep) for s in pending):
                log(f"r{rep} gave up: {[(s, count(s, rep)) for s in pending]}")
                return 1
            time.sleep(60)
        log(f"r{rep} complete")
    log("ALL REPETITIONS COMPLETE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
