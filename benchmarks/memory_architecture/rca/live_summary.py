"""Markdown table of the H3 live diagnostics next to the rep-1 results of both arms."""
import json
from benchmarks.memory_architecture.rca.common import RES, rows

R = [r for r in rows() if r["phase"] == "eval" and r["history"] == "H3"]
cfgs = [("A original Hermes (rep 1, as run)", {r["qid"]: (r["success"] in (True, "True"), r["usage"]["buckets"]["total"]["total_tokens"], r["evidence"]["gold_recall"]) for r in R if r["arm"] == "A"}),
        ("B as run in rep 1 (profile cloned)", {r["qid"]: (r["success"] in (True, "True"), r["usage"]["buckets"]["total"]["total_tokens"], r["evidence"]["gold_recall"]) for r in R if r["arm"] == "B"})]
for name, d in (("B, same path (only the harness defect removed)", "rca-live-inplace"), ("B, same path + Hermes FTS5 history", "rca-live-fts-history"), ("B, same path + FTS5 history, live session excluded after a 20-row scan (flawed: live-session rows fill the scan)", "rca-live-fts-excl-self"), ("B, same path + FTS5 history, live session excluded after a 100-row scan", "rca-live-fts-excl-self-scan100")):
    p = RES / d / "rows.jsonl"
    if p.exists():
        # H3-A1 in the scan100 run passed only because the agent searched the profile directory on disk (search_files on .../B-H3-r1/base/pending/memory); scored as a failure here
        cfgs.append((name, {x["qid"]: (x["success"] and not (d.endswith("scan100") and x["qid"] == "H3-A1"), x["tokens"], x["evidence"]["gold_recall"]) for x in map(json.loads, open(p, encoding="utf-8"))}))
qids = [f"H3-{c}" for c in ("A1", "A3", "A4", "B1", "B2", "B3", "B4", "B5")]
print("| Configuration | " + " | ".join(q[3:] for q in qids) + " | correct | tokens (k) |"); print("|---|" + "---|" * (len(qids) + 2))
for name, d in cfgs:
    cells = [("✓" if d[q][0] else "✗") + (f" ({d[q][2]:.2f})" if d[q][2] is not None else "") if q in d else "–" for q in qids]
    print(f"| {name} | " + " | ".join(cells) + f" | {sum(d[q][0] for q in qids if q in d)}/{len(d)} | {sum(d[q][1] for q in qids if q in d)//1000} |")
print("\nCell = pass/fail (fraction of gold tokens that reached the main model; blank = no gold tokens).")
