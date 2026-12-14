"""Development comparison of the full-prefix and the lean memory review on multi-turn conversations with known expected memories.

Same conversations and scoring as the earlier memory-writing experiments (benchmarks/remaining_experiments: extraction_data.py,
extraction_heldout.py, extraction_reconcile.py; `score` of extract_bench.py), run through real Hermes with GPT-6 Luna via openai-codex
in throwaway profiles (the benchmark's own profile builder). Arms differ ONLY in `memory.review_request`.

  python -m benchmarks.memory_architecture.lean_dev --stage lean-dev --convs D E F --arms full lean [--learning off|on] [--concurrency 2]
"""
import argparse, json, glob, os, re, shutil, sqlite3, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[1] / "benchmarks" / "remaining_experiments"))
from benchmarks.memory_architecture import runner as R, scoring  # noqa: E402
from benchmarks.complete_architecture import common as C, runner as CR  # noqa: E402
from benchmarks.memory_architecture.rca import ingestion_breakdown as IB  # noqa: E402
import extract_bench as EB  # noqa: E402
import extraction_data, extraction_heldout, extraction_reconcile  # noqa: E402

CONVS = {**extraction_data.CONVERSATIONS, **extraction_heldout.HELD, **extraction_reconcile.RECONCILE}
PY = str(Path(C.ROOT) / "benchmarks" / "hermes_vs_memd" / "envs" / "fork-py3140" / "Scripts" / "python.exe")


def config(arm, learning):
    text = C.CONFIG_B   # the optimized configuration (lean review); the "full" arm is its documented rollback
    if arm == "full":
        text = text.replace("  review_request: lean\n", "", 1)
        assert "review_request" not in text
    if learning == "off":
        text = text[:text.index("learning:")] + "learning:\n  provider: none\n"
    return text


def categorize(log):
    """Tokens by request category from a usage tap log, plus per-review latency."""
    out, lat = {}, []
    for line in open(log, encoding="utf-8"):
        r = json.loads(line)
        u = r.get("usage")
        if not u or "input_tokens" not in u or not str(r.get("url", "")).endswith(("/responses", "/completions")):
            continue
        cat = IB.category(r)
        a = out.setdefault(cat, dict(calls=0, input=0, cached=0, uncached=0, output=0, total=0, latency_s=0.0))
        cached = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
        a["calls"] += 1; a["input"] += u["input_tokens"]; a["cached"] += cached; a["uncached"] += u["input_tokens"] - cached
        a["output"] += u["output_tokens"]; a["total"] += u["total_tokens"]; a["latency_s"] += r.get("latency_s", 0)
        if cat.startswith("memory review"):
            lat.append(r.get("latency_s", 0))
    return out, lat


def store_records(home):
    db = glob.glob(str(Path(home) / "memd" / "memories-*.db"))[0]
    with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as c:
        rows = c.execute("SELECT namespace, payload FROM memories ORDER BY rowid").fetchall()
    out = []
    for namespace, payload in rows:
        rec = json.loads(payload)
        md = rec.get("metadata") or {}
        out.append({"content": rec["content"], "target": "user" if namespace.endswith(":user") else "memory", "kind": rec.get("kind", "semantic"),
                    "origin": md.get("write_origin", ""), "replaced": [p["content"] for p in json.loads(md.get("history") or "[]")]})
    return out


def run_one(stage_dir, conv_id, arm, learning, rep):
    conv = CONVS[conv_id]
    run_dir = R.RUNROOT / stage_dir.name / f"{arm}-{conv_id}-r{rep}"
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    home = run_dir / "home"
    C.make_home("B", home)
    (home / "config.yaml").write_text(config(arm, learning), encoding="utf-8")
    usage_conv, usage_ret = run_dir / "usage-conv.jsonl", run_dir / "usage-retention.jsonl"
    turns, seed = run_dir / "turns.json", run_dir / "seed.json"
    turns.write_text(json.dumps(conv.turns), encoding="utf-8")
    seed.write_text(json.dumps([list(x) for x in conv.seed]), encoding="utf-8")
    t0 = time.time()
    done = subprocess.run([PY, str(HERE / "lean_worker.py"), str(home), str(C.ROOT), str(turns), str(seed)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=7200, env={**C.clean_env(home, usage_conv), "PYTHONIOENCODING": "utf-8"}, cwd=str(run_dir))
    if done.returncode or "@@" not in done.stdout:
        raise RuntimeError((done.stdout + done.stderr)[-2000:])
    session = json.loads(done.stdout.split("@@", 1)[1].splitlines()[0])
    wall = time.time() - t0
    C.stop_memd(home)
    time.sleep(2)
    records = store_records(home)
    score = EB.score(conv, records)
    cats, lat = categorize(usage_conv)
    # subsequent task accuracy: one fresh process per question in the same profile (their own reviews are counted separately)
    retention = []
    for gold_id, question, pattern in conv.retention:
        ws = run_dir / f"ws-{gold_id}"
        ws.mkdir(exist_ok=True)
        res, inv, tot, att, bad = R.invoke("B", home, ws, question + " Put only the final answer in answer.txt in the current folder.", 420, usage_ret)
        ans = (ws / "answer.txt").read_text(encoding="utf-8", errors="replace") if (ws / "answer.txt").exists() else ""
        retention.append({"gold": gold_id, "ok": bool(re.search(pattern, ans, re.I)), "answer": ans[:200]})
    C.stop_memd(home)
    ret_cats, _ = categorize(usage_ret)
    row = {"arm": arm, "conv": conv_id, "rep": rep, "learning": learning, "wall_s": round(wall), "turns": len(conv.turns), "tokens": cats, "review_latency_s": lat,
           "retention_tokens": ret_cats, "records": len(records), "score": {k: v for k, v in score.items() if k not in ("per_gold",)},
           "per_gold": score["per_gold"], "retention": retention, "stored": records,
           "reviews": [{k: v for k, v in r.items() if k != "reply"} | {"reply_chars": len(r["reply"])} for r in session["reconciliations"]],
           "replies": [r["reply"] for r in session["reconciliations"]], "final_wait_s": session["turns"][-1].get("final_review_wait_s"),
           "unfinished_reviews": session["turns"][-1].get("unfinished_reviews")}
    C.purge_credentials(home)
    shutil.copytree(run_dir / "usage-conv.jsonl", stage_dir / "usage" / f"{arm}-{conv_id}-r{rep}-conv.jsonl") if False else None
    (stage_dir / "usage").mkdir(exist_ok=True)
    shutil.copy2(usage_conv, stage_dir / "usage" / f"{arm}-{conv_id}-r{rep}-conv.jsonl")
    if usage_ret.exists():
        shutil.copy2(usage_ret, stage_dir / "usage" / f"{arm}-{conv_id}-r{rep}-retention.jsonl")
    for _ in range(10):
        shutil.rmtree(run_dir, ignore_errors=True)
        if not run_dir.exists():
            break
        time.sleep(3)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True)
    ap.add_argument("--convs", nargs="+", required=True)
    ap.add_argument("--arms", nargs="+", default=["full", "lean"])
    ap.add_argument("--learning", default="off", choices=["off", "on"])
    ap.add_argument("--reps", type=int, nargs="+", default=[1])
    ap.add_argument("--concurrency", type=int, default=2)
    a = ap.parse_args()
    stage = HERE / "results" / a.stage
    stage.mkdir(parents=True, exist_ok=True)
    rows_path = stage / "rows.jsonl"
    done = {(r["arm"], r["conv"], r["rep"]) for r in map(json.loads, open(rows_path, encoding="utf-8"))} if rows_path.exists() else set()
    jobs = [(c, arm, rep) for rep in a.reps for c in a.convs for arm in a.arms if (arm, c, rep) not in done]
    print(len(jobs), "jobs", flush=True)

    def work(j):
        c, arm, rep = j
        try:
            row = run_one(stage, c, arm, a.learning, rep)
        except Exception as e:  # keep going; the failed cell stays missing
            print(f"[{CR.now()}] FAILED {arm} {c}: {str(e)[-500:]}", flush=True)
            return
        CR.append_row(rows_path, row)
        t = row["tokens"]; tot = sum(v["total"] for v in t.values()); rv = sum(v["total"] for k, v in t.items() if k.startswith("memory review"))
        print(f"[{CR.now()}] {arm} {c}: recalled {row['score']['recalled']}/{row['score']['gold']} updates {row['score']['updates_right']}/{row['score']['updates']} stale {row['score']['stale_records']} "
              f"redundant {row['score']['redundant']} retention {sum(x['ok'] for x in row['retention'])}/{len(row['retention'])} tokens {tot:,} review {rv:,}", flush=True)

    with ThreadPoolExecutor(a.concurrency) as ex:
        list(ex.map(work, jobs))


if __name__ == "__main__":
    main()
