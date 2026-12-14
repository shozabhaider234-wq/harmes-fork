"""Comparison of the H3 diagnostic configurations (A original, B as run, B path-fixed only, C, D...)."""
import json, sys
from benchmarks.memory_architecture.rca.common import RES, rows

Q = [f"H3-{c}" for c in ("A1", "A3", "A4", "B1", "B2", "B3", "B4", "B5")]
UNANS = {"H3-B5"}
cfg = {}
R = [r for r in rows() if r["phase"] == "eval" and r["history"] == "H3"]
for arm, name in (("A", "A original Hermes (rep 1)"), ("B", "B as run in rep 1 (cloned path, invalid)")):
    cfg[name] = {r["qid"]: dict(ok=r["success"] in (True, "True"), tokens=r["usage"]["buckets"]["total"]["total_tokens"],
                                uncached=r["usage"]["buckets"]["total"]["input_tokens"] - r["usage"]["buckets"]["total"].get("cached_tokens", 0),
                                gold=r["evidence"]["gold_recall"], mem=r.get("memory_tool_calls", 0), hist=r.get("history_tool_calls", 0), detail=r["detail"])
                 for r in R if r["arm"] == arm}
def load(d, label):
    p = RES / d / "rows.jsonl"
    if p.exists():
        cfg[label] = {x["qid"]: dict(ok=x["success"] and not x.get("private_path_access"), tokens=x["tokens"], uncached=x.get("uncached_input"), gold=x["evidence"]["gold_recall"],
                                      mem=sum(v for k, v in x["tool_names"].items() if k == "memd_memory"), hist=0, detail=x["detail"]) for x in map(json.loads, open(p, encoding="utf-8"))}
load("rca-live-inplace", "B path fixed only (old plugin, same path)")
load("fix-diag-C", "C identity + FTS5 history")
load("fix-diag-D", "D C + paging, list, guidance")
load("fix-diag-D2", "D2 D + per-term list hits")
load("fix-diag-D3", "D3 D2 + read whole message (source slices)")
load("fix-diag-D4", "D4 D3 + earlier-conversation search note (checkpoint 2)")
print("| Configuration | " + " | ".join(q[3:] for q in Q) + " | correct | wrong-abstain | gold reached (mean) | memory calls | tokens (k) | uncached input (k) |")
print("|---|" + "---|" * (len(Q) + 6))
for name, d in cfg.items():
    n = [q for q in Q if q in d]
    wrong_abst = sum(1 for q in n if not d[q]["ok"] and "abstained" in d[q]["detail"] and q not in UNANS)
    golds = [d[q]["gold"] for q in n if d[q]["gold"] is not None]
    print(f"| {name} | " + " | ".join(("✓" if d[q]["ok"] else "✗") if q in d else "–" for q in Q) + f" | {sum(d[q]['ok'] for q in n)}/{len(n)} | {wrong_abst} | "
          f"{(sum(golds)/len(golds)):.2f} | {sum(d[q]['mem'] for q in n)} | {sum(d[q]['tokens'] for q in n)//1000} | {(str(sum((d[q]['uncached'] or 0) for q in n)//1000) if any(d[q]['uncached'] for q in n) else '–')} |")
