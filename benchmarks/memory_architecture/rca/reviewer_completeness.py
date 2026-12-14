"""For gold tokens the reviewer SAW but no record holds: what did it do with the message that carried them? (cap-lean / cap-frozen review logs)
Usage: python -m benchmarks.memory_architecture.rca.reviewer_completeness"""
import collections, json, re
from benchmarks.memory_architecture import world
from benchmarks.memory_architecture.rca.common import RES

H = {h.id: h for h in world.build_heldout4()}
for arm, stage in (("lean-only", "cap-lean"), ("frozen", "cap-frozen")):
    c = collections.Counter(); ex = []
    for hid, h in H.items():
        store = json.load(open(RES / stage / "stores" / f"{hid}.json", encoding="utf-8"))
        recs = [r for r in store["records"] if not r.get("superseded_by")]
        reviews = [json.loads(l) for l in open(RES / stage / f"review-{hid}.jsonl", encoding="utf-8")]
        for q in h.questions:
            for tok in dict.fromkeys(q.gold):
                t = tok.lower()
                if any(t in r["content"].lower() for r in recs):
                    continue
                for rv in reviews:
                    ids = [i for i, m in rv["messages"].items() if t in m.lower()]
                    if not ids:
                        continue
                    try:
                        ops = json.loads(rv["reply"])["operations"]
                    except Exception:
                        ops = None
                    mine = [o for o in (ops or []) if any(i in (o.get("sources") or []) for i in ids)]
                    size = max(len(rv["messages"][i]) for i in ids)
                    kind = "long message (notes dump)" if size > 1500 else "short statement"
                    if ops is None: how = "reply could not be parsed"
                    elif any(o.get("action") == "skip" for o in mine) and not any(o.get("action") != "skip" for o in mine): how = "reviewer said skip (already stored)"
                    elif not mine: how = "no operation cites the message"
                    elif any(any(t in (o.get("content") or "").lower() for _ in [0]) for o in mine): how = "wrote it, but it never became a standing record (" + ",".join(sorted({o2[1] for o2 in rv.get('outcomes', []) if t in o2[4].lower()})) + ")"
                    else: how = "wrote other facts from the message, not this one"
                    c[(kind, how)] += 1
                    if kind == "short statement" and len(ex) < 12: ex.append((hid, q.id, tok, how, rv["messages"][ids[0]][:110].replace("\n", " ")))
                    break
    print(f"\n== {arm}: gold tokens seen by a review but not stored: {sum(c.values())}")
    for (kind, how), v in sorted(c.items(), key=lambda kv: (kv[0][0], -kv[1])): print(f"   {v:3d}  {kind:26s} {how}")
    for e in ex: print("     e.g.", e)
