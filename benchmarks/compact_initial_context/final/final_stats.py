"""Final comparison: group by store size and setup, pair by question, bootstrap over questions."""
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

results = Path(sys.argv[1])
since = Path(sys.argv[2]).stat().st_mtime

SIZES = {0: "small", 35: "medium", 120: "large"}
ARMS = {"json": "old", "plain": "new"}
# size -> arm -> list of runs, each (file, status, rows)
runs = defaultdict(lambda: defaultdict(list))
files = 0
for path in sorted(results.glob("completion-benchmark-guidance-control-*.json"), key=lambda p: p.stat().st_mtime):
    if path.stat().st_mtime < since:
        continue
    payload = json.loads(path.read_text(encoding="utf-8"))
    size = SIZES[payload.get("distractors") or 0]
    arm = ARMS[payload["snapshot_presentation_variant"]]
    runs[size][arm].append((path.name, payload.get("status"), payload.get("rows", [])))
    files += 1
print("run files:", files)


def mem(r):
    return (r.get("memory_tool_calls") or {}).get("memd_memory", 0)


METRICS = {
    "model calls": lambda r: r["usage"]["api_calls"],
    "memory tool calls": mem,
    "total tokens": lambda r: r["usage"]["total_tokens"],
    "input tokens": lambda r: r["usage"]["input_tokens"],
    "cached input": lambda r: r["usage"]["cached_input_tokens"],
    "new input": lambda r: r["usage"]["uncached_input_tokens"],
    "output": lambda r: r["usage"]["output_tokens"],
    "new input + output": lambda r: r["usage"]["uncached_input_tokens"] + r["usage"]["output_tokens"],
}
GROUPS = {
    "all": lambda q: True,
    "original 35": lambda q: q[0] != "S",
    "fresh A,B,E,F,G": lambda q: q[0] in "ABEFG",
    "after compaction C,D": lambda q: q[0] in "CD",
    "visible fresh A,E": lambda q: q[0] in "AE",
    "late-written B": lambda q: q[0] == "B",
    "corrected S": lambda q: q[0] == "S",
}


def by_question(size, arm):
    table = defaultdict(list)
    for _, _, rows in runs[size][arm]:
        for r in rows:
            if r["completed"]:
                table[r["question_id"]].append(r)
    return table


def compare(old, new, ids, reps, label):
    """old/new: question -> rows. Sums are means per question summed over ids, times reps."""
    random.seed(7)
    print(f"  -- {label} ({len(ids)} questions)")
    for name, value in METRICS.items():
        pairs = [(sum(map(value, old[q])) / len(old[q]), sum(map(value, new[q])) / len(new[q])) for q in ids]
        a = sum(p[0] for p in pairs) * reps
        b = sum(p[1] for p in pairs) * reps
        change = (b - a) / a * 100 if a else 0.0
        boot = []
        for _ in range(20000):
            sample = random.choices(pairs, k=len(pairs))
            x = sum(p[0] for p in sample)
            if x:
                boot.append((sum(p[1] for p in sample) - x) / x * 100)
        boot.sort()
        rng = f"{boot[int(len(boot) * .025)]:+.1f}..{boot[int(len(boot) * .975)]:+.1f}" if boot else "n/a"
        print(f"     {name:20} {a:>11,.0f} -> {b:>11,.0f}  {change:+7.1f}%  [{rng}]")


pooled = {"old": defaultdict(list), "new": defaultdict(list)}
for size in ("small", "medium", "large"):
    reps = len(runs[size]["old"])
    print(f"\n=================== {size} store: {reps} old runs, {len(runs[size]['new'])} new runs")
    for arm in ("old", "new"):
        for file, status, rows in runs[size][arm]:
            done = [r for r in rows if r["completed"]]
            s = lambda k: sum(METRICS[k](r) for r in done)
            truncated = {(r.get("compact_initial_context") or {}).get("truncated") for r in done}
            tc = [(r.get("compact_initial_context") or {}).get("token_count") for r in done]
            tc = [t for t in tc if t]
            print(f"  {arm} {sum(bool(r['answer_correct']) for r in done)}/{len(done)}/{len(rows)} "
                  f"calls {s('model calls'):>3} mem {s('memory tool calls'):>3} total {s('total tokens'):>8,} "
                  f"new+out {s('new input + output'):>8,} snap_tokens {min(tc, default=None)}-{max(tc, default=None)} "
                  f"truncated {truncated} [{status}]")
    old, new = by_question(size, "old"), by_question(size, "new")
    for q, rows in old.items():
        pooled["old"][(size, q)].extend(rows)
    for q, rows in new.items():
        pooled["new"][(size, q)].extend(rows)
    ids = sorted(set(old) & set(new))
    for label, keep in GROUPS.items():
        chosen = [q for q in ids if keep(q)]
        if chosen:
            compare(old, new, chosen, reps, label)

print("\n=================== pooled over sizes (mean per question per size, one pass over each size)")
keys = sorted(set(pooled["old"]) & set(pooled["new"]))
for label, keep in GROUPS.items():
    chosen = [k for k in keys if keep(k[1])]
    compare(pooled["old"], pooled["new"], chosen, 1, label)

print("\n=================== raw totals over every completed run")
for arm in ("old", "new"):
    done = [r for size in runs for _, _, rows in runs[size][arm] for r in rows if r["completed"]]
    print(f"  {arm}: n={len(done)} correct={sum(bool(r['answer_correct']) for r in done)} "
          + " ".join(f"{k}={sum(map(v, done)):,}" for k, v in METRICS.items()))
    stale = [r for r in done if r["question_id"].startswith("S-")]
    print(f"     corrected-fact questions right {sum(bool(r['answer_correct']) for r in stale)}/{len(stale)}, "
          f"with a lookup {sum(mem(r) > 0 for r in stale)}, calls {sum(r['usage']['api_calls'] for r in stale)}, "
          f"tokens {sum(r['usage']['total_tokens'] for r in stale):,}")

print("\n=================== wrong or incomplete rows")
for size in runs:
    for arm in runs[size]:
        for file, status, rows in runs[size][arm]:
            for r in rows:
                if not r["completed"] or not r["answer_correct"]:
                    print(f"  {size} {arm} {r['question_id']} done={r['completed']} mem={mem(r)} "
                          f"err={r.get('provider_error')} | {str(r.get('actual_answer'))[:200]}".replace("\n", " "))
