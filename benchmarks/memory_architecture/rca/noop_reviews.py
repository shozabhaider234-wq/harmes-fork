"""Why did each of the 95 memory reviews of the fresh held-out ingestion (arm B) run, and what did the 30 no-op ones look at?
Maps every review request to its ingestion session through the process id in the usage tap, then to the generated session text
(world.build_heldout2), the session's form, and whether the session carries evidence for any question and whether that evidence
ended up in the store. Usage: python -m benchmarks.memory_architecture.rca.noop_reviews"""
import collections, glob, json, re
from benchmarks.memory_architecture import world
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

H = {h.id: h for h in world.build_heldout2()}
rows = [json.loads(l) for l in open(RES / "fx2-heldout" / "rows.jsonl", encoding="utf-8")]
pers = {(r["history"], r["rep"]): r["persistence"]["questions"] for r in rows if r["phase"] == "ingest-final" and r["arm"] == "B"}
table = []
for f in sorted(glob.glob(str(RES / "fx2-heldout/usage/B-*-ingest.jsonl"))):
    name = f.replace("\\", "/").split("/")[-1]
    hid, rep = name.split("-")[1], int(name.split("-")[2][1])
    events = [json.loads(l) for l in open(f, encoding="utf-8")]
    order, reviews = [], {}
    for e in events:
        if e.get("event") == "start" and e.get("argv", [None, None])[:2] == ["hermes.exe", "chat"]:
            order.append(e["pid"])
        u = e.get("usage")
        if u and "input_tokens" in u and str(e.get("url", "")).endswith(("/responses", "/completions")) and ib.category(e).startswith("memory review"):
            reviews.setdefault(e["pid"], []).append(u)
    sessions = H[hid].sessions
    for idx, pid in enumerate(order):
        for u in reviews.get(pid, []):
            s = sessions[idx] if idx < len(sessions) else None
            text = s["text"] if s else ""
            gold_here = []
            for q in H[hid].questions:
                for gi, tok in enumerate(q.gold):
                    if tok.lower() in text.lower():
                        gold_here.append((q.id, gi, gi in pers[(hid, rep)][q.id]["in_memory"]))
            table.append(dict(hist=hid, rep=rep, session=idx, form=s["form"] if s else "?", chars=len(text), out=u["output_tokens"], inp=u["input_tokens"],
                              noop=u["output_tokens"] <= 60, gold_here=len(gold_here), gold_stored=sum(1 for g in gold_here if g[2])))
print(f"reviews mapped: {len(table)}")
noop = [t for t in table if t["noop"]]
print(f"no-op reviews: {len(noop)}  (input tokens {sum(t['inp'] for t in noop):,})")
print("form of the session reviewed: no-op", dict(collections.Counter(t["form"] for t in noop)), "| all", dict(collections.Counter(t["form"] for t in table)))
print("no-op reviews of sessions that carry gold evidence:", sum(1 for t in noop if t["gold_here"]), "of", len(noop),
      "| of those, gold tokens in the session", sum(t["gold_here"] for t in noop), "stored (by any review)", sum(t["gold_stored"] for t in noop))
print("no-op reviews of sessions with NO gold evidence:", sum(1 for t in noop if not t["gold_here"]))
useful = [t for t in table if not t["noop"]]
print("productive reviews: sessions with gold", sum(1 for t in useful if t["gold_here"]), "of", len(useful), "| gold tokens in them", sum(t["gold_here"] for t in useful), "stored", sum(t["gold_stored"] for t in useful))
by = collections.defaultdict(lambda: [0, 0])
for t in table:
    by[t["form"]][1] += 1; by[t["form"]][0] += t["noop"]
print("no-op share by session form:", {k: f"{a}/{b}" for k, (a, b) in by.items()})
json.dump(table, open(RES.parent / "rca" / "noop_reviews.json", "w", encoding="utf-8"), indent=0)
