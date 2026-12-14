"""Live A/B/C benchmark runner on real Hermes CLI processes (GPT-6 Luna via openai-codex).

  A  original Hermes (baseline checkout), native behaviour          profile <root>/home-A
  B  our optimized Hermes (memd), learning disabled                  profile <root>/home-B
  C  our optimized Hermes, trajectory learning enabled               profile <root>/home-C
stages: train (arm C only, train tasks: attempt, score, scripted correction if it failed, session end reviews)
        freeze (C: no further learning, retrieval only)   test (any arms, kinds test/control)
usage: python run_live_suite.py <root> <stage> [--arms A,B,C] [--kinds test,control] [--reps 1] [--cats api,db]
Results append to <root>/results.jsonl and are resumable. The Codex login is copied into the throwaway homes; run
`python run_live_suite.py <root> cleanup` afterwards to delete it.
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
import suite  # noqa: E402
import live_setup  # noqa: E402

ENVS = ROOT / "benchmarks" / "hermes_vs_memd" / "envs"
HX = {"A": ENVS / "upstream-py3140" / "Scripts" / "hermes.exe", "B": ENVS / "fork-py3140" / "Scripts" / "hermes.exe"}
HX["C"] = HX["B"]


def home(root, arm):
    return Path(root) / f"home-{arm}"


def ensure_home(root, arm):
    h = home(root, arm)
    if not h.exists():
        live_setup.main(str(h), {"A": "baseline", "B": "control", "C": "learn"}[arm])
    return h


def hermes(root, arm, workdir, args, timeout=600):
    env = os.environ.copy()
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE"):
        env.pop(k, None)
    h = home(root, arm)
    env["HERMES_HOME"], env["HERMES_RUNTIME_DIR"] = str(h), str(h / "runtime")
    t = time.time()
    try:
        r = subprocess.run([str(HX[arm]), "chat", *args], cwd=workdir, env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        out, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or "") if isinstance(e.stdout, str) else "", -9
    m = re.search(r"--resume (\S+)", out)
    return {"session": m.group(1) if m else None, "seconds": round(time.time() - t, 1), "rc": rc, "tail": out[-300:]}


def session_usage(root, arm, session):
    try:
        db = sqlite3.connect(home(root, arm) / "state.db", timeout=10)
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT input_tokens, output_tokens, cache_read_tokens, api_call_count, tool_call_count, message_count "
                         "FROM sessions WHERE id=?", (session,)).fetchone()
        injected = db.execute("SELECT count(*) FROM messages WHERE session_id=? AND (content LIKE '%Learned procedures that may apply%' "
                              "OR api_content LIKE '%Learned procedures that may apply%')", (session,)).fetchone()[0]
        db.close()
        return {**(dict(row) if row else {}), "procedure_text_messages": injected}
    except Exception as e:
        return {"usage_error": type(e).__name__}


def done_keys(path):
    if not Path(path).exists():
        return set()
    return {(r["stage"], r["arm"], r["task"], r["rep"]) for r in map(json.loads, Path(path).read_text(encoding="utf-8").splitlines() if Path(path).read_text(encoding="utf-8") else [])}


def run_task(root, arm, t, rep, stage):
    wd = Path(root) / "work" / f"{stage}-{arm}-{t['id']}-{rep}"
    if wd.exists():
        shutil.rmtree(wd, ignore_errors=True)
    wd.mkdir(parents=True)
    suite.materialize(t, wd)
    rec = {"stage": stage, "arm": arm, "task": t["id"], "category": t["category"], "kind": t["kind"], "rep": rep}
    first = hermes(root, arm, wd, ["-q", t["prompt"]])
    ok, detail = t["score"](wd)
    rec.update(pass_first=ok, turn1=first)
    session = first["session"]
    if stage == "train":
        if not ok and t.get("correction") and session:
            second = hermes(root, arm, wd, ["--resume", session, "-q", t["correction"]])
            rec["turn2"] = second
            rec["pass_after_correction"] = t["score"](wd)[0]
            rec["corrected"] = True
        else:
            rec["corrected"] = False
            rec["note"] = "passed on first attempt: no failure to learn from" if ok else "no correction available"
    rec["pass"] = ok
    rec["detail"] = "" if ok else detail
    rec["usage"] = session_usage(root, arm, session) if session else {}
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("stage", choices=["train", "freeze", "test", "cleanup"])
    ap.add_argument("--arms", default="A,B,C")
    ap.add_argument("--kinds", default="test,control")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--cats", default="")
    a = ap.parse_args()
    root = Path(a.root)
    root.mkdir(parents=True, exist_ok=True)
    if a.stage == "cleanup":
        for arm in "ABC":
            (home(root, arm) / "auth.json").unlink(missing_ok=True)
        print("credentials removed")
        return
    results = root / "results.jsonl"
    if a.stage == "freeze":
        cfg = home(root, "C") / "config.yaml"
        text = cfg.read_text(encoding="utf-8")
        text = re.sub(r"periodic_turns: \d+", "periodic_turns: 0", text).replace("session_end: true", "session_end: false")
        cfg.write_text(text, encoding="utf-8")
        print("C learning frozen (retrieval only)")
        return
    arms = ["C"] if a.stage == "train" else a.arms.split(",")
    kinds = ["train"] if a.stage == "train" else a.kinds.split(",")
    cats = a.cats.split(",") if a.cats else None
    seen = done_keys(results)
    for arm in arms:
        ensure_home(root, arm)
    for rep in range(a.reps):
        for t in suite.TASKS:
            if t["kind"] not in kinds or (cats and t["category"] not in cats):
                continue
            for arm in arms:
                if (a.stage, arm, t["id"], rep) in seen:
                    continue
                rec = run_task(root, arm, t, rep, a.stage)
                with results.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                print(a.stage, arm, t["id"], rep, "pass" if rec["pass"] else "FAIL", rec["turn1"]["seconds"], flush=True)


if __name__ == "__main__":
    main()
