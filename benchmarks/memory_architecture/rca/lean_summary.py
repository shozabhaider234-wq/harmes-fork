"""Full-prefix vs lean memory review on the multi-turn development conversations: tokens by category, latency, memory quality.
Usage: python -m benchmarks.memory_architecture.rca.lean_summary [stage]"""
import collections, json, statistics as st, sys
from benchmarks.memory_architecture.rca.common import RES

stage = sys.argv[1] if len(sys.argv) > 1 else "lean-dev"
rows = [json.loads(l) for l in open(RES / stage / "rows.jsonl", encoding="utf-8")]
arms = ["full", "lean"]


def agg(arm, convs=None):
    rs = [r for r in rows if r["arm"] == arm and (convs is None or r["conv"] in convs)]
    t = collections.Counter(); rev = collections.Counter(); main = collections.Counter(); lat = []
    q = collections.Counter()
    for r in rs:
        for cat, v in r["tokens"].items():
            tgt = rev if cat.startswith("memory review") else main if cat == "main agent" else None
            for k in ("calls", "input", "cached", "uncached", "output", "total"):
                t[k] += v[k]
                if tgt is not None: tgt[k] += v[k]
        lat += r["review_latency_s"]
        s = r["score"]
        for k in ("recalled", "gold", "updates_right", "updates", "stale_records", "redundant", "polluted", "records", "kind_right", "kind_checked", "target_right", "target_checked"):
            q[k] += s.get(k, 0)
        q["retention_ok"] += sum(x["ok"] for x in r["retention"]); q["retention_n"] += len(r["retention"])
        q["reviews_noop"] += sum(1 for rv in r["reviews"] if not rv.get("done"))
        q["reviews"] += len(r["reviews"])
    return rs, t, rev, main, lat, q


print(f"stage {stage}: {len(rows)} runs; conversations {sorted({r['conv'] for r in rows})}; reps {sorted({r['rep'] for r in rows})}")
for arm in arms:
    rs, t, rev, main, lat, q = agg(arm)
    print(f"\n== {arm}: {len(rs)} conversations")
    print(f"  review calls {rev['calls']}  input {rev['input']:,} (cached {rev['cached']:,}, uncached {rev['uncached']:,})  output {rev['output']:,}  total {rev['total']:,}  per call input {rev['input']//max(1,rev['calls']):,}  latency mean {st.mean(lat) if lat else 0:.1f}s median {st.median(lat) if lat else 0:.1f}s")
    print(f"  main agent calls {main['calls']}  total {main['total']:,} (uncached {main['uncached']:,})   all tokens {t['total']:,}")
    print(f"  recalled {q['recalled']}/{q['gold']}  updates {q['updates_right']}/{q['updates']}  stale {q['stale_records']}  redundant {q['redundant']}  polluted {q['polluted']}  records {q['records']}  kind {q['kind_right']}/{q['kind_checked']}  target {q['target_right']}/{q['target_checked']}  retention {q['retention_ok']}/{q['retention_n']}  reviews {q['reviews']} (no committed operation {q['reviews_noop']})")
print("\nper conversation (rep): arm review tokens | all tokens | recalled | updates | stale | redundant | retention")
for r in sorted(rows, key=lambda r: (r["conv"], r["rep"], r["arm"])):
    rv = sum(v["total"] for k, v in r["tokens"].items() if k.startswith("memory review")); tot = sum(v["total"] for v in r["tokens"].values()); s = r["score"]
    print(f"  {r['conv']} r{r['rep']} {r['arm']:5s} {rv:8,d} | {tot:9,d} | {s['recalled']}/{s['gold']} | {s['updates_right']}/{s['updates']} | {s['stale_records']} | {s['redundant']} | {sum(x['ok'] for x in r['retention'])}/{len(r['retention'])}")
