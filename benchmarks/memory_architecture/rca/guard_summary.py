"""Current lean architecture vs lean + main-agent guard on fresh held-out histories. Usage: python -m benchmarks.memory_architecture.rca.guard_summary STAGE_LEAN STAGE_GUARD"""
import collections, json, math, sys
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

ok = lambda r: r["success"] in (True, "True") and not r.get("private_path_access")
stages = sys.argv[1:3] or ["fx6-w-lean", "fx6-w-guard"]
labels = ["A lean (current)", "B lean + main-agent guard"]
res = {}
print("| metric | " + " | ".join(labels) + " |\n|---|---|---|")
vals = {}
for lab, st in zip(labels, stages):
    rows = [json.loads(l) for l in open(RES / st / "rows.jsonl", encoding="utf-8")]
    ev = [r for r in rows if r["phase"] == "eval" and r["arm"] == "B"]
    fin = [r for r in rows if r["phase"] == "ingest-final" and r["arm"] == "B"]
    ib.STAGE = st
    agg = ib.table("B")
    g = lambda cat: agg.get(cat, collections.Counter())
    rev = sum(a["total"] for c, a in agg.items() if c.startswith("memory review"))
    learn = g("procedural learning")["total"] + g("other auxiliary")["total"]
    main = g("main agent")
    ing = sum(r["usage"]["buckets"]["total"]["total_tokens"] for r in fin)
    evt = sum(r["usage"]["buckets"]["total"]["total_tokens"] for r in ev)
    s = sum(ok(r) for r in ev)
    gold = [r["evidence"]["gold_recall"] for r in ev if r["evidence"].get("gold_recall") is not None]
    gg = nn = 0
    for f in fin:
        for v in f["persistence"]["questions"].values():
            gg += len(v["in_memory"]); nn += v["n_gold"]
    abst = sum(1 for r in ev if not ok(r) and str(r.get("detail", "")).startswith("abstained") and r.get("abstain_type") != "unanswerable")
    ing_calls = sum(f["tool_names"].get("memd_memory", 0) for f in fin)
    vals[lab] = {"correct": f"{s}/{len(ev)}", "ingestion total": f"{ing:,}", "  main agent": f"{main['total']:,} ({main['calls']} rounds)", "  memory review": f"{rev:,}",
                 "  learning + outcome": f"{learn:,}", "  other (titles)": f"{ing - main['total'] - rev - learn:,}", "evaluation tokens": f"{evt:,}", "total tokens": f"{ing + evt:,}",
                 "tokens per success": f"{(ing + evt) // max(1, s):,}", "ingestion uncached input": f"{sum(a['uncached'] for a in agg.values()):,}",
                 "ingestion cached input": f"{sum(a['cached'] for a in agg.values()):,}", "memd_memory calls in ingestion": str(ing_calls),
                 "memory calls in evaluation": str(sum(r.get("memory_tool_calls", 0) for r in ev)), "store coverage (gold tokens)": f"{gg}/{nn}",
                 "gold reached model": f"{sum(gold)/len(gold):.2f}", "incorrect abstentions": str(abst),
                 "update (B4) correct": f"{sum(ok(r) for r in ev if r['comp']=='B4')}/{sum(1 for r in ev if r['comp']=='B4')}",
                 "multi-session (B2)": f"{sum(ok(r) for r in ev if r['comp']=='B2')}/{sum(1 for r in ev if r['comp']=='B2')}"}
    res[lab] = {r["qid"] + str(r["rep"]): ok(r) for r in ev}
for k in vals[labels[0]]:
    print(f"| {k} | " + " | ".join(vals[l][k] for l in labels) + " |")
a, b = res[labels[0]], res[labels[1]]
print(f"\npaired: only {labels[0]} {sum(a[k] and not b[k] for k in a)}, only {labels[1]} {sum(b[k] and not a[k] for k in a)}")
