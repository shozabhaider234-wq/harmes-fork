"""A (original) vs B (current full-prefix review) vs C (lean review) on the held-out static suites. Usage: python -m benchmarks.memory_architecture.rca.lean_live_summary"""
import collections, json, math
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

SETS = {"Y1-Y4 (2 reps)": [("A original", "fx2-heldout", "A"), ("B full-prefix review", "fx2-heldout", "B"), ("C lean review", "fx4-lean-y", "B")],
        "Z1-Z4 fresh (1 rep)": [("A original", "fx5-z-ab", "A"), ("B full-prefix review", "fx5-z-ab", "B"), ("C lean review", "fx5-z-lean", "B")]}
CAT = {"B1": "retrieval", "B4": "update", "B2": "multi-session", "A3": "aggregation", "B5": "abstention/conflict", "A4": "abstention/conflict"}
ok = lambda r: r["success"] in (True, "True") and not r.get("private_path_access")


def mcnemar(a, b):
    n = a + b
    return 1.0 if not n else min(1.0, 2 * sum(math.comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n)


results = {}
for title, arms in SETS.items():
    print(f"\n### {title}")
    print("| arm | correct | ingestion tokens (uncached / cached / output) | review tokens | evaluation tokens | total | tokens per success | store coverage (gold tokens in memd) | gold reached model | incorrect abstentions | update (B4) | multi-session |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for label, stage, arm in arms:
        rows = [json.loads(l) for l in open(RES / stage / "rows.jsonl", encoding="utf-8")]
        ev = [r for r in rows if r["phase"] == "eval" and r["arm"] == arm]
        fin = [r for r in rows if r["phase"] == "ingest-final" and r["arm"] == arm]
        tot = lambda rs: sum(r["usage"]["buckets"]["total"]["total_tokens"] for r in rs)
        ib.STAGE = stage
        agg = ib.table(arm)
        unc = sum(a["uncached"] for a in agg.values()); cac = sum(a["cached"] for a in agg.values()); out = sum(a["output"] for a in agg.values())
        rev = sum(a["total"] for c, a in agg.items() if c.startswith("memory review"))
        s = sum(ok(r) for r in ev)
        gold = [r["evidence"]["gold_recall"] for r in ev if r["evidence"].get("gold_recall") is not None]
        g = n = 0
        for f in fin:
            for v in f["persistence"]["questions"].values():
                g += len(v["in_memory"]); n += v["n_gold"]
        abst = sum(1 for r in ev if not ok(r) and str(r.get("detail", "")).startswith("abstained") and r.get("abstain_type") != "unanswerable")
        cat = lambda c: (sum(ok(r) for r in ev if CAT[r["comp"]] == c), sum(1 for r in ev if CAT[r["comp"]] == c))
        ing, evt = tot(fin), tot(ev)
        print(f"| {label} | {s}/{len(ev)} | {ing:,} ({unc:,} / {cac:,} / {out:,}) | {rev:,} | {evt:,} | {ing + evt:,} | {(ing + evt) // max(1, s):,} | {g}/{n} | {sum(gold)/len(gold):.2f} | {abst} | {cat('update')[0]}/{cat('update')[1]} | {cat('multi-session')[0]}/{cat('multi-session')[1]} |")
        results[(title, label)] = {r["qid"] + str(r["rep"]): ok(r) for r in ev}
    keys = [(t, l) for (t, l) in results if t == title]
    for x, y in ((1, 0), (2, 0), (2, 1)):
        a, b = results[keys[x]], results[keys[y]]
        only_x = sum(a[k] and not b[k] for k in a); only_y = sum(b[k] and not a[k] for k in a)
        print(f"- {keys[x][1]} vs {keys[y][1]}: only first {only_x}, only second {only_y}, exact McNemar p = {mcnemar(only_x, only_y):.3f}")
