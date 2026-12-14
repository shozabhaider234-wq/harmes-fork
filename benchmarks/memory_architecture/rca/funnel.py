"""Failure funnel per arm over the rep-1 static questions that have gold evidence (n_gold > 0)."""
import json
from benchmarks.memory_architecture.rca.common import rows

R = rows()
pers = {}
for r in R:
    if r["phase"] == "ingest-final":
        for qid, v in r["persistence"]["questions"].items():
            pers[(r["arm"], qid)] = v
ev = [r for r in R if r["phase"] == "eval"]
out = {}
for arm in "AB":
    rs = [r for r in ev if r["arm"] == arm and r["evidence"]["n_gold"] > 0]
    n = len(rs)
    def frac(f): return sum(1 for r in rs if f(r))
    P = lambda r: pers[(arm, r["qid"])]
    out[arm] = [
        ("gold-bearing questions", n),
        ("gold provided in conversation (validated)", n),
        ("ALL gold in persisted session DB", frac(lambda r: len(P(r)["in_sessions"]) == r["evidence"]["n_gold"])),
        ("ALL gold in structured memory store (B: memd+MEMORY.md, A: MEMORY.md)", frac(lambda r: len(P(r)["in_memory"]) == r["evidence"]["n_gold"])),
        ("ANY gold in structured memory", frac(lambda r: len(P(r)["in_memory"]) > 0)),
        ("ANY gold retrieved via a tool result", frac(lambda r: bool(r["evidence"]["gold_tool"]))),
        ("ANY gold reached the main model (any source)", frac(lambda r: bool(r["evidence"]["gold_any"]))),
        ("ALL gold reached the main model", frac(lambda r: r["evidence"].get("gold_recall") == 1)),
        ("answered correctly", frac(lambda r: r["success"] in (True, "True"))),
    ]
for i in range(len(out["A"])):
    print(f"{out['A'][i][0]:<75} A={out['A'][i][1]:>3}  B={out['B'][i][1]:>3}")
