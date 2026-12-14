"""Replay the single-turn signal gate over the evaluated jobs of arm G (gate OFF) of the learning suite: would it have skipped a job that produced a procedure?
Usage: python -m benchmarks.memory_architecture.rca.gate_replay <suite root>"""
import collections, json, sqlite3, sys
from pathlib import Path
from memd.clients.python.learning_runner import worth_evaluating

root = Path(sys.argv[1] if len(sys.argv) > 1 else "C:/Users/bench/AppData/Local/Temp/ma_runs/gate-suite")
tot = collections.Counter()
for rep in sorted(root.glob("rep*")):
    home = rep / "home-G"
    ldb = sqlite3.connect(f"file:{(home / 'learning' / 'learning.db').as_posix()}?mode=ro", uri=True); ldb.row_factory = sqlite3.Row
    sdb = sqlite3.connect(f"file:{(home / 'state.db').as_posix()}?mode=ro", uri=True); sdb.row_factory = sqlite3.Row
    for job in ldb.execute("SELECT * FROM review_jobs ORDER BY created_at" if "created_at" in [c[1] for c in ldb.execute("pragma table_info(review_jobs)")] else "SELECT * FROM review_jobs"):
        msgs = [dict(r) for r in sdb.execute("SELECT id, role FROM messages WHERE session_id=? AND id BETWEEN ? AND ? ORDER BY id", (job["session_id"], job["start_id"], job["end_id"]))]
        exps = [dict(r) for r in ldb.execute("SELECT * FROM experience_refs WHERE session_id=? AND message_end_id>=? AND message_start_id<=?", (job["session_id"], job["start_id"], job["end_id"]))]
        old = worth_evaluating(msgs, json.loads(job["triggers"]), exps)
        new = worth_evaluating(msgs, json.loads(job["triggers"]), exps, single_turn_signal_gate=True)
        produced = job["status"] == "done"
        key = ("produced a procedure" if produced else "empty (evaluated)" if old else "already skipped")
        tot[(key, "kept" if new else "skipped by the gate")] += 1
        if old and not new:
            print(f"  {rep.name} job {job['job_id'][-6:]} triggers {job['triggers']} user turns {sum(m['role']=='user' for m in msgs)} signals {[json.loads(e['signals']) for e in exps]} -> {job['status']}")
print({f"{a} / {b}": n for (a, b), n in sorted(tot.items())})
