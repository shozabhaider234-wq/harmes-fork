"""Summary of the fresh held-out validation: success by category, total tokens (ingestion + background + evaluation), tokens per success,
evidence reach, abstention, paired exact McNemar. Usage: python -m benchmarks.memory_architecture.rca.heldout_summary [stage ...]"""
import json, math, sys, collections
from benchmarks.memory_architecture.rca.common import RES

stages = sys.argv[1:] or ["fx-heldout"]
rows = [json.loads(l) for st in stages for l in open(RES / st / "rows.jsonl", encoding="utf-8")]
CAT = {"B1": "retrieval (exact/paraphrased)", "B4": "knowledge update", "B2": "multi-session reasoning", "A3": "exhaustive aggregation", "B5": "abstention / conflict", "A4": "abstention / conflict"}
tok = lambda r: r["usage"]["buckets"]["total"]["total_tokens"]
unc = lambda r: r["usage"]["buckets"]["total"]["input_tokens"] - r["usage"]["buckets"]["total"].get("cached_tokens", 0)
ev = [r for r in rows if r["phase"] == "eval"]
ing = [r for r in rows if r["phase"] == "ingest-final"]   # cumulative per history (sessions + drain); summing the per-session rows too double counts
ok = lambda r: r["success"] in (True, "True") and not r.get("private_path_access")


def mcnemar(a_only, b_only):
    n = a_only + b_only
    if n == 0:
        return 1.0
    k = min(a_only, b_only)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


print(f"stages {stages}: {len(ev)} evaluated questions, {len(ing)} ingestion rows")
for arm in "AB":
    e = [r for r in ev if r["arm"] == arm]
    i = [r for r in ing if r["arm"] == arm]
    s = sum(ok(r) for r in e)
    et, it = sum(tok(r) for r in e), sum(tok(r) for r in i)
    print(f"\nARM {arm}: success {s}/{len(e)}  eval tokens {et:,}  ingestion+background {it:,}  total {et + it:,}  tokens/success {((et + it) // max(1, s)):,}  "
          f"eval tokens/success {(et // max(1, s)):,}  uncached eval input {sum(unc(r) for r in e):,}")
    for cat in dict.fromkeys(CAT.values()):
        c = [r for r in e if CAT[r["comp"]] == cat]
        print(f"   {cat:34s} {sum(ok(r) for r in c)}/{len(c)}")
    g = [r["evidence"]["gold_recall"] for r in e if r["evidence"].get("gold_recall") is not None]
    full = [r for r in e if r["evidence"].get("gold_complete")]
    wrong_abst = [r for r in e if not ok(r) and str(r.get("detail", "")).startswith("abstained") and r.get("abstain_type") != "unanswerable"]
    print(f"   gold reached model: mean {sum(g)/max(1,len(g)):.2f}, complete in {len(full)}/{len(g)}; incorrect abstentions {len(wrong_abst)}; "
          f"memory calls {sum(r.get('memory_tool_calls', 0) for r in e)}, history calls {sum(r.get('history_tool_calls', 0) for r in e)}")
key = lambda r: (r["qid"], r["rep"])
A = {key(r): ok(r) for r in ev if r["arm"] == "A"}
B = {key(r): ok(r) for r in ev if r["arm"] == "B"}
common = sorted(set(A) & set(B))
a_only = sum(A[k] and not B[k] for k in common); b_only = sum(B[k] and not A[k] for k in common)
print(f"\npaired ({len(common)} pairs): only A {a_only}, only B {b_only}, both {sum(A[k] and B[k] for k in common)}, neither {sum(not A[k] and not B[k] for k in common)}; exact McNemar p={mcnemar(a_only, b_only):.3f}")
