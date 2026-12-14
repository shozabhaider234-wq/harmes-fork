"""Stage-by-stage loss table for the 12 B1/B4 objectives (rep 1). Writes rca/b1_b4_pipeline.csv and prints markdown."""
import json, csv
from pathlib import Path
from benchmarks.memory_architecture.rca.common import rows, RES

R = rows()
pers = {(r["arm"], q): v for r in R if r["phase"] == "ingest-final" for q, v in r["persistence"]["questions"].items()}
ev = {(r["arm"], r["qid"]): r for r in R if r["phase"] == "eval"}
out = []
for h in ("H1", "H2", "H3", "H4", "H5", "H6"):
    for c in ("B1", "B4"):
        qid = f"{h}-{c}"
        a, b = ev[("A", qid)], ev[("B", qid)]
        pa, pb = pers[("A", qid)], pers[("B", qid)]
        t = json.load(open(RES / f"rep1-static/traces/B-{h}-r1-{qid}.json", encoding="utf-8"))
        res = [e for e in t if "result" in e and e["result"] == "memd_memory"]
        recall_empty = bool(res) and res[0]["head"].rstrip().endswith('[]"}')
        hist_calls = sum('"history"' in e.get("args", "") for e in t if e.get("call") == "memd_memory")
        out.append(dict(q=qid, n_gold=a["evidence"]["n_gold"],
                        s2_in_session_db=f"{len(pb['in_sessions'])}/{pb['n_gold']}", s5_in_memd_store=f"{len(pb['in_memory'])}/{pb['n_gold']}",
                        B_recall_returned_empty=recall_empty, B_history_calls=hist_calls, B_gold_reached_llm=b["evidence"]["gold_recall"], B_correct=b["success"] in (True, "True"),
                        A_native_memory_has_gold=f"{len(pa['in_memory'])}/{pa['n_gold']}", A_session_search_calls=a["history_tool_calls"], A_gold_reached_llm=a["evidence"]["gold_recall"], A_correct=a["success"] in (True, "True")))
with open(Path(__file__).parent / "b1_b4_pipeline.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
print("| " + " | ".join(out[0]) + " |"); print("|" + "---|" * len(out[0]))
for o in out: print("| " + " | ".join(str(v) for v in o.values()) + " |")
