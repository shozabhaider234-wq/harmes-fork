"""Live A/B/C benchmark on the fresh suite (suite2). One independent replicate = three fresh profiles (A, B, C):
  A original Hermes checkout (native behaviour) | B optimized memory, learning off | C optimized memory + trajectory learning
In a replicate, C first runs the training tasks (attempt, score, scripted correction if it failed or if the task is the temporary-
instruction case, session end -> review), then learning is FROZEN (retrieval only) and every arm runs the held-out and control tasks.
usage: python run_suite2.py <root> <rep> [--only-train] [--skip-train]
Rows are appended to <root>/rep<rep>/results.jsonl. The Codex login is copied into the throwaway homes; run `cleanup` after.
"""
import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import live_setup  # noqa: E402
import suite2  # noqa: E402

ENVS = ROOT / "benchmarks" / "hermes_vs_memd" / "envs"
HX = {"A": ENVS / "upstream-py3140" / "Scripts" / "hermes.exe", "B": ENVS / "fork-py3140" / "Scripts" / "hermes.exe"}
HX["C"] = HX["B"]
HX["G"] = HX["B"]
MODE = {"A": "baseline", "B": "control", "C": "learn", "G": "learn_nogate"}   # G: C with the single-turn signal gate off
INJECT = "Learned procedures that may apply"


def home(rep_dir, arm):
    return Path(rep_dir) / f"home-{arm}"


def ensure_home(rep_dir, arm):
    h = home(rep_dir, arm)
    if not h.exists():
        live_setup.main(str(h), MODE[arm])
    return h


def hermes(rep_dir, arm, workdir, args, timeout=600):
    env = os.environ.copy()
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE"):
        env.pop(k, None)
    h = home(rep_dir, arm)
    env["HERMES_HOME"], env["HERMES_RUNTIME_DIR"] = str(h), str(h / "runtime")
    t = time.time()
    try:
        r = subprocess.run([str(HX[arm]), "chat", *args], cwd=workdir, env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        out, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout if isinstance(e.stdout, str) else ""), -9
    m = re.search(r"--resume (\S+)", out)
    return {"session": m.group(1) if m else None, "seconds": round(time.time() - t, 1), "rc": rc}


def inspect_session(rep_dir, arm, session, follow):
    """Usage plus what actually reached the model: injected procedure text, and whether the agent acted on it."""
    info = {"session": session}
    if not session:
        return info
    try:
        db = sqlite3.connect(home(rep_dir, arm) / "state.db", timeout=10)
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, api_call_count, tool_call_count, "
                         "message_count, estimated_cost_usd, actual_cost_usd, cost_status FROM sessions WHERE id=?", (session,)).fetchone()
        info.update(dict(row) if row else {})
        msgs = db.execute("SELECT role, content, api_content, tool_calls FROM messages WHERE session_id=? ORDER BY id", (session,)).fetchall()
        block = ""
        calls = []
        errors = 0
        for m in msgs:
            for field in (m["api_content"], m["content"]):
                if field and INJECT in field and m["role"] == "user" and not block:
                    i = field.index(INJECT)
                    block = field[i:i + 1500].split("\n\n")[0]
            if m["role"] == "assistant" and m["tool_calls"]:
                calls.append(m["tool_calls"])
            if m["role"] == "tool" and m["content"] and re.search(r'"exit_code": (?!0\b)-?\d+', m["content"]):
                errors += 1
        info["injected_procedures"] = block
        info["injected_chars"] = len(block)
        info["tool_error_results"] = errors
        info["followed_procedure"] = bool(follow and re.search(follow, "\n".join(calls), re.I))
        db.close()
    except Exception as e:  # keep the row; mark the failure
        info["inspect_error"] = type(e).__name__
    return info


def run_task(rep_dir, arm, t, rep, stage, always_correct=False):
    wd = Path(rep_dir) / "work" / f"{stage}-{arm}-{t['id']}"
    if wd.exists():
        shutil.rmtree(wd, ignore_errors=True)
    wd.mkdir(parents=True)
    service = suite2.Service(t["server"]) if t["server"] else None
    port = service.port if service else None
    try:
        suite2.materialize(t, wd, port)
        rec = {"stage": stage, "arm": arm, "task": t["id"], "category": t["category"], "kind": t["kind"], "rep": rep}
        first = hermes(rep_dir, arm, wd, ["-q", suite2.prompt_for(t, port)])
        ok, detail = t["score"](wd)
        rec.update(pass_first=ok, turn1=first)
        session = first["session"]
        rec["service_requests"] = service.count if service else None
        if stage == "train" and t.get("correction") and session and (not ok or always_correct):
            second = hermes(rep_dir, arm, wd, ["--resume", session, "-q", t["correction"]])
            rec.update(corrected=True, turn2=second, pass_after_correction=t["score"](wd)[0])
        elif stage == "train":
            rec["corrected"] = False
        rec["pass"] = ok
        rec["detail"] = "" if ok else detail
        rec["inspect"] = inspect_session(rep_dir, arm, session, t.get("follow", ""))
        return rec
    finally:
        if service:
            service.close()


def dump_learning(rep_dir, arm="C"):
    path = home(rep_dir, arm) / "learning" / "learning.db"
    if not path.exists():
        return {}
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    out = {"procedures": [dict(r) for r in db.execute("select * from procedures")],
           "versions": [dict(r) for r in db.execute("select procedure_id, revision, action, reason, validation_level, validation_status, state from procedure_versions")],
           "jobs": [{k: r[k] for k in ("job_id", "session_id", "triggers", "start_id", "end_id", "status", "attempts", "result")} for r in db.execute("select * from review_jobs")],
           "ledger": [dict(r) for r in db.execute("select * from learning_ledger")]}
    db.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("rep", type=int, nargs="?", default=0)
    ap.add_argument("--only-train", action="store_true")
    ap.add_argument("--skip-train", action="store_true")
    ap.add_argument("--cleanup", action="store_true")
    ap.add_argument("--arms", default="ABC", help="e.g. CG: learning arm with the gate (C) and without (G)")
    a = ap.parse_args()
    root = Path(a.root)
    if a.cleanup:
        for p in root.glob("rep*/home-*/auth.json"):
            p.unlink()
        print("credentials removed")
        return
    rep_dir = root / f"rep{a.rep}"
    rep_dir.mkdir(parents=True, exist_ok=True)
    results = rep_dir / "results.jsonl"
    done = {(r["stage"], r["arm"], r["task"]) for r in map(json.loads, results.read_text(encoding="utf-8").splitlines())} if results.exists() else set()

    def log(rec):
        with results.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(a.rep, rec["stage"], rec["arm"], rec["task"], "pass" if rec["pass"] else "FAIL", rec["turn1"]["seconds"], flush=True)

    for arm in a.arms:
        ensure_home(rep_dir, arm)
    learn = [x for x in a.arms if MODE[x].startswith("learn")]
    if not a.skip_train:
        for arm in learn:
            for t in suite2.TASKS:
                if t["kind"] in ("train", "train_abstain") and ("train", arm, t["id"]) not in done:
                    log(run_task(rep_dir, arm, t, a.rep, "train", always_correct=(t["kind"] == "train_abstain")))
            (rep_dir / (f"learning_after_training.json" if arm == "C" else f"learning_after_training_{arm}.json")).write_text(
                json.dumps(dump_learning(rep_dir, arm), indent=1, default=str), encoding="utf-8")
            cfg = home(rep_dir, arm) / "config.yaml"
            text = re.sub(r"periodic_turns: \d+", "periodic_turns: 0", cfg.read_text(encoding="utf-8")).replace("session_end: true", "session_end: false")
            cfg.write_text(text, encoding="utf-8")
    if a.only_train:
        return
    order = a.arms
    tests = [t for t in suite2.TASKS if t["kind"] in ("held", "control")]
    for i, t in enumerate(tests):
        for arm in (order[i % len(order):] + order[:i % len(order)]):   # rotate arm order across tasks
            if ("test", arm, t["id"]) not in done:
                log(run_task(rep_dir, arm, t, a.rep, "test"))
    for arm in learn:
        (rep_dir / ("learning_after_test.json" if arm == "C" else f"learning_after_test_{arm}.json")).write_text(json.dumps(dump_learning(rep_dir, arm), indent=1, default=str), encoding="utf-8")
    leak = {arm: sorted(p.name for p in (home(rep_dir, arm) / "memories").glob("*")) if (home(rep_dir, arm) / "memories").exists() else [] for arm in "AB"}
    (rep_dir / "native_memory_files.json").write_text(json.dumps(leak), encoding="utf-8")


if __name__ == "__main__":
    main()
