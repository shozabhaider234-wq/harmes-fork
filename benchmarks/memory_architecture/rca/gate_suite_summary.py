"""Learning gate on vs off on the trajectory-learning live suite (benchmarks/trajectory_learning/live/suite2.py).
Arm C = trajectory learning with the single-turn signal gate (default), G = the same with `single_turn_signal_gate: false`.
Usage: python -m benchmarks.memory_architecture.rca.gate_suite_summary <root>"""
import collections, json, sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "C:/Users/bench/AppData/Local/Temp/ma_runs/gate-suite")
for rep_dir in sorted(root.glob("rep*")):
    rows = [json.loads(l) for l in open(rep_dir / "results.jsonl", encoding="utf-8")]
    print(f"\n== {rep_dir.name}")
    for arm in "CG":
        suffix = "" if arm == "C" else f"_{arm}"
        tr = rep_dir / f"learning_after_training{suffix}.json"
        te = rep_dir / f"learning_after_test{suffix}.json"
        d = json.load(open(te if te.exists() else tr, encoding="utf-8"))
        d_tr = json.load(open(tr, encoding="utf-8"))
        jobs = collections.Counter(j["status"] for j in d_tr["jobs"])
        reasons = collections.Counter((json.loads(j["result"] or "{}").get("reason") or "evaluated") for j in d_tr["jobs"])
        led = d_tr["ledger"]
        tok = sum(l["input_tokens"] + l["output_tokens"] for l in led)
        train = [r for r in rows if r["stage"] == "train" and r["arm"] == arm]
        test = [r for r in rows if r["stage"] == "test" and r["arm"] == arm]
        procs = d_tr["procedures"]
        active = [p for p in procs if p.get("state") == "active"]
        inj = sum(1 for r in test if r["inspect"].get("injected_procedures"))
        fol = sum(1 for r in test if r["inspect"].get("followed_procedure"))
        held = [r for r in test if r["kind"] == "held"]
        ctrl = [r for r in test if r["kind"] == "control"]
        print(f"  {arm}: training sessions {len(train)}  learning jobs {dict(jobs)}  ({dict(reasons)})  evaluator calls {len(led)}  tokens {tok:,}  procedures {len(procs)} (active {len(active)}): {[p['title'][:50] for p in procs]}")
        print(f"     tests: held-out pass {sum(r['pass'] for r in held)}/{len(held)} (first try {sum(bool(r.get('pass_first')) for r in held)}), control pass {sum(r['pass'] for r in ctrl)}/{len(ctrl)}; procedure injected in {inj}, followed in {fol} of {len(test)} test sessions")
