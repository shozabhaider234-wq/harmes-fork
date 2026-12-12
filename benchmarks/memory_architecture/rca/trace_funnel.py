"""Per-question summary of what the B arm's memory tool returned in the preserved rep-1 static traces."""
import json, glob, re, collections, sys
from benchmarks.memory_architecture.rca.common import RES

out = []
for f in sorted(glob.glob(str(RES / "rep1-static/traces/B-*.json"))):
    t = json.load(open(f, encoding="utf-8"))
    name = f.split("\\")[-1].split("/")[-1][:-5]
    calls, results = [], []
    for e in t:
        if "call" in e: calls.append((e["call"], e.get("args", "")[:160]))
        if "result" in e: results.append((e["result"], e.get("head", ""), e.get("chars")))
    recalls = [(c, a) for c, a in calls if c == "memd_memory"]
    empty = [r for r in results if r[0] == "memd_memory" and r[1].rstrip().endswith("[]\"}")]
    nonempty_recall = [r for r in results if r[0] == "memd_memory" and "summary" in r[1]]
    final = [e["assistant"] for e in t if "assistant" in e]
    out.append(dict(name=name, n_memd_calls=len(recalls), empty_results=len(empty), nonempty=len(nonempty_recall),
                    actions=collections.Counter(re.findall(r'"action":"(\w+)"', " ".join(a for _, a in recalls))),
                    final=(final[-1][:60] if final else "")))
for o in out: print(o["name"], o["n_memd_calls"], "empty:", o["empty_results"], "hits:", o["nonempty"], dict(o["actions"]), "|", o["final"].replace("\n", " "))
print("TOTAL questions", len(out), "with >=1 memd call", sum(o["n_memd_calls"] > 0 for o in out),
      "all-empty recall", sum(o["n_memd_calls"] > 0 and o["nonempty"] == 0 for o in out), "any non-empty", sum(o["nonempty"] > 0 for o in out))
