"""Pilot: the single-call evaluator on the development scenarios with the real model (GPT-6 Luna via openai-codex).

usage: python run_pilot.py [out.json]      (real model calls; needs this machine's Codex login)
Everything except the model call is the production path: real SessionDB schema, durable job, runner, policy, store.
"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "outcome_detection"))
import model  # noqa: E402  (also puts the repo and the plugin directory on sys.path)

from hermes_state import SessionDB  # noqa: E402
from memd.clients.python import learning_runner as runner  # noqa: E402
from memd.clients.python.learning_db import LearningDB  # noqa: E402
from memd.clients.python.learning_jobs import LearningJobs  # noqa: E402
from memd.clients.python.procedure_store import ProcedureStore  # noqa: E402
import importlib, os  # noqa: E402
scenarios = importlib.import_module(os.environ.get('SCEN', 'tl_scenarios'))  # SCEN=tl_heldout for the held-out set


def build_session(path, messages):
    db = SessionDB(path)
    db.create_session("s1", "cli")
    n = 0
    for role, content, *meta in messages:
        meta = meta[0] if meta else {}
        if role == "assistant" and meta:
            db.append_message("s1", "assistant", content, tool_calls=[{"id": f"c{n}", "type": "function", "function": {
                "name": meta["name"], "arguments": json.dumps({"command": meta["args"]})}}])
        elif role == "tool":
            db.append_message("s1", "tool", content, tool_name=meta["name"], tool_call_id=f"c{n - 1}")
        else:
            db.append_message("s1", role, content)
        n += 1
    return n


def classify(results, store, seeded):
    kinds = set()
    for r in results:
        res = r["result"]
        if res == "inserted_active":
            kinds.add("active_insert")
        elif res in ("inserted_candidate", "candidate_kept"):
            kinds.add("candidate")
        elif res in ("updated", "enriched", "superseded"):
            kinds.add("modify")
        elif res == "conflict_recorded":
            kinds.add("conflict")
        elif res == "skipped_known":
            kinds.add("skip")
    return kinds or {"none"}


def main(out_path):
    rows, total_calls = [], 0
    for sc in scenarios.SCENARIOS:
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            last = build_session(d / "state.db", sc["messages"])
            db = LearningDB(d / "learning.db")
            jobs, store = LearningJobs(db), ProcedureStore(db)
            for seed in sc.get("existing", []):
                store.insert(scope="global", state="active", validation_level=2, confidence=0.9, source="seed", **seed)
            jobs.record_experience("s1", "global", 1, last)
            jobs.note_turn("s1", "global", last)
            jobs.enqueue("s1", "session_end")
            import sqlite3
            deps = runner.Deps(jobs=jobs, store=store, session_conn=lambda: sqlite3.connect(d / "state.db"),
                               complete=model.completer())
            started = time.time()
            out = runner.drain(deps, limit=3)
            tokens = jobs.ledger_totals()
            results = out[0].get("operations", []) if out else []
            kinds = classify(results, store, bool(sc.get("existing")))
            if "expect" in sc:
                active = [p for p in store.list() if p["state"] == "active" and p["source"] == "trajectory" or p["state"] == "active" and p["source"].startswith(("proposal", "supersedes"))]
                cand = [p for p in store.list() if p["state"] == "candidate"]
                got_state = "active" if active else ("candidate" if cand else "none")
                ok = (bool(active) if sc["expect"] == "active" else (not active) if sc["expect"] == "inactive" else bool(active or cand))
                kinds = {got_state}
                sc = {**sc, "accept": {sc["expect"]}}
            else:
                ok = kinds <= (sc["accept"] | {"none"}) and bool(kinds & sc["accept"] or kinds == {"none"} and "none" in sc["accept"])
            total_calls += tokens["calls"]
            rows.append({"id": sc["id"], "accept": sorted(sc["accept"]), "got": sorted(kinds), "ok": ok,
                         "status": out[0]["status"] if out else None, "reason": out[0].get("reason") if out else None,
                         "assessment": out[0].get("assessment") if out else None, "rejected": out[0].get("rejected") if out else None,
                         "operations": [{k: r.get(k) for k in ("action", "title", "result", "level", "status", "reasons")} for r in results],
                         "procedures": [{k: p[k] for k in ("title", "guidance", "conditions", "exceptions", "state", "validation_level")}
                                        for p in store.list() if p["source"] == "trajectory" or p["source"].startswith(("proposal", "supersedes"))],
                         "tokens": tokens, "seconds": round(time.time() - started, 1)})
            print(f"{sc['id']:34} accept={sorted(sc['accept'])} got={sorted(kinds)} {'OK ' if ok else 'MISS'} calls={tokens['calls']}", flush=True)
    summary = {"scenarios": len(rows), "ok": sum(r["ok"] for r in rows), "model_calls": total_calls,
               "input_tokens": sum(r["tokens"]["input_tokens"] for r in rows), "cached_tokens": sum(r["tokens"]["cached_tokens"] for r in rows),
               "output_tokens": sum(r["tokens"]["output_tokens"] for r in rows)}
    print(json.dumps(summary))
    Path(out_path).write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results/pilot-dev.json")
