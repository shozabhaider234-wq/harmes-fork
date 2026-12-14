"""Which gold facts does each configuration's structured memory hold, and for the ones that are missing, where did they get lost?
Reads results/cap-lean (lean only) and results/cap-frozen (frozen architecture): stores/<hist>.json (records, parked proposals, sizes) and
review-<hist>.jsonl (what every reconciling review was shown, replied and what the store did with it).
Usage: python -m benchmarks.memory_architecture.rca.capacity_analysis"""
import collections, json, re
from benchmarks.memory_architecture import world
from benchmarks.memory_architecture.rca.common import RES

H = {h.id: h for h in world.build_heldout4()}
ARMS = {"lean-only": "cap-lean", "frozen": "cap-frozen"}
COMP = {"B1": "preference/setting (durable)", "B4": "update (current state)", "B2": "multi-fact sum", "B3": "dates/events", "A3": "aggregate over many records", "A4": "correction/override", "A1": "settings"}


def load(stage):
    out = {}
    for hid in H:
        sp = RES / stage / "stores" / f"{hid}.json"
        if not sp.exists():
            continue
        store = json.load(open(sp, encoding="utf-8"))
        rp = RES / stage / f"review-{hid}.jsonl"
        reviews = [json.loads(l) for l in open(rp, encoding="utf-8")] if rp.exists() else []
        out[hid] = (store, reviews)
    return out


def tokens_of(h):
    for q in h.questions:
        for i, tok in enumerate(dict.fromkeys(q.gold)):
            yield q, i, tok


data = {arm: load(stage) for arm, stage in ARMS.items()}
stats = collections.defaultdict(collections.Counter)
rows = []
for arm, d in data.items():
    for hid, (store, reviews) in d.items():
        recs = [r for r in store["records"] if not r.get("superseded_by")]
        for q, i, tok in tokens_of(H[hid]):
            t = tok.lower()
            held = [r for r in recs if t in r["content"].lower()]
            hist = [r for r in store["records"] if r.get("history") and t in str(r["history"]).lower()]
            ev = [rv for rv in reviews if any(t in m.lower() for m in rv["messages"].values())]
            ops = [o for rv in ev for o in rv.get("outcomes", []) if t in o[4].lower()]
            if held:
                how = "stored by the review" if any(r["origin"] == "background_review" for r in held) else "stored by the main agent only"
                cat = "stored"
            else:
                skipped = [s for rv in ev for s in rv.get("skipped", []) if t in json.dumps(s[1]).lower()]
                if not ev:
                    cat, how = "lost", "no review received the evidence"
                elif any(o[1] == "full" for o in ops):
                    cat, how = "lost", "reviewer wrote it; the store was full (parked as a pending proposal)"
                elif hist:
                    cat, how = "lost", "consolidated into another record (earlier text kept in its history)"
                elif ops:
                    cat, how = "lost", "reviewer's write was refused or replaced later (" + ",".join(sorted({o[1] for o in ops})) + ")"
                elif skipped:
                    cat, how = "lost", "reviewer judged it already stored (skip), but no record holds it"
                else:
                    cat, how = "lost", "reviewer saw the evidence and wrote no operation for it (omitted / judged not worth keeping)"
            pend = any(t in json.dumps(p).lower() for p in store.get("pending", []))
            rows.append(dict(arm=arm, hist=hid, q=q.id, comp=q.comp, token=tok, cat=cat, how=how, pending=pend, kinds=sorted({r["kind"] for r in held}), targets=sorted({r["target"] for r in held})))
            stats[arm][(cat, how)] += 1
        stats[arm]["records"] += len(store["records"]); stats[arm]["semantic_chars_memory"] += store["semantic_chars"].get("memory", 0)
        stats[arm]["semantic_chars_user"] += store["semantic_chars"].get("user", 0); stats[arm]["pending_proposals"] += len(store.get("pending", []))
        stats[arm]["db_bytes"] += store["db_bytes"]; stats[arm]["reviews"] += len(reviews)
        stats[arm]["reviews_with_full"] += sum(1 for rv in reviews if any(o[1] == "full" for o in rv.get("outcomes", [])))
        stats[arm]["reviews_no_operation"] += sum(1 for rv in reviews if not rv.get("outcomes"))
for arm in ARMS:
    s = stats[arm]
    n = sum(v for k, v in s.items() if isinstance(k, tuple))
    stored = sum(v for k, v in s.items() if isinstance(k, tuple) and k[0] == "stored")
    print(f"\n== {arm}: gold tokens stored {stored}/{n}; records {s['records']}, standing chars memory {s['semantic_chars_memory']} user {s['semantic_chars_user']} (summed over 4 histories), "
          f"parked proposals {s['pending_proposals']}, reviews {s['reviews']} (with a 'full' write {s['reviews_with_full']}, with no operation {s['reviews_no_operation']}), db {s['db_bytes']:,} bytes")
    for (cat, how), v in sorted(((k, v) for k, v in s.items() if isinstance(k, tuple)), key=lambda kv: (kv[0][0], -kv[1])):
        print(f"   {cat:7s} {v:3d}  {how}")
a = {(r["hist"], r["q"], r["token"]): r for r in rows if r["arm"] == "lean-only"}
b = {(r["hist"], r["q"], r["token"]): r for r in rows if r["arm"] == "frozen"}
both = [k for k in a if k in b]
print("\n== held by lean-only but missing in frozen:")
for k in both:
    if a[k]["cat"] == "stored" and b[k]["cat"] == "lost":
        print(f"   {k[0]} {k[1]:7s} {COMP.get(a[k]['comp'], a[k]['comp']):32s} {k[2][:34]!r:38s} lean: {a[k]['how']} | frozen: {b[k]['how']}")
print("held by frozen but missing in lean-only:", sum(1 for k in both if a[k]["cat"] == "lost" and b[k]["cat"] == "stored"),
      "| held by both:", sum(1 for k in both if a[k]["cat"] == b[k]["cat"] == "stored"), "| lost in both:", sum(1 for k in both if a[k]["cat"] == b[k]["cat"] == "lost"))
json.dump(rows, open(RES.parent / "rca" / "capacity_analysis.json", "w", encoding="utf-8"), indent=0, ensure_ascii=False)
