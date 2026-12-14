"""Which ingestion sessions never reached a memory review, and why (selector rule), for the two capacity-analysis configurations.
Usage: python -m benchmarks.memory_architecture.rca.unreviewed_sessions"""
import collections, json, re
from agent import review_selector as rs
from benchmarks.memory_architecture import world
from benchmarks.memory_architecture.rca.common import RES

H = {h.id: h for h in world.build_heldout4()}
for arm, stage in (("lean-only", "cap-lean"), ("frozen", "cap-frozen")):
    c = collections.Counter(); detail = []
    for hid, h in H.items():
        reviews = [json.loads(l) for l in open(RES / stage / f"review-{hid}.jsonl", encoding="utf-8")]
        seen = " ".join(m for rv in reviews for m in rv["messages"].values())
        for s in h.sessions:
            text = s["text"]
            reviewed = text.strip()[:80] in seen
            trace = json.load(open(RES / stage / "traces" / f"{hid}-s{s['idx']:02d}.json", encoding="utf-8"))
            acts = [re.search(r'"action"\s*:\s*"(\w+)"', e["args"]).group(1) for e in trace if e.get("call") == "memd_memory" and re.search(r'"action"\s*:\s*"(\w+)"', e["args"])]
            if reviewed:
                c["reviewed"] += 1; continue
            if not rs.is_statement(text):
                why = "not a statement by the selector (no first-person cue, a question, or a request)"
            elif acts:
                why = "turn called memd_memory (" + ",".join(sorted(set(acts))) + ") so the selector counts it as already saved"
            else:
                why = "other"
            c[why] += 1
            detail.append((hid, s["idx"], s["form"], why[:60], text[:90].replace("\n", " ")))
    print(f"\n== {arm}: sessions {sum(c.values())}: " + "; ".join(f"{v} {k}" for k, v in c.items()))
    for d in detail: print("   ", d)
