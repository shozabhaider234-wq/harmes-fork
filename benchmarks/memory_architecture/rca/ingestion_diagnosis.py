"""Review / learning / main-agent statistics behind docs/research/memory-ingestion-token-diagnosis.md (reads the fx2-heldout usage logs, agent logs and rows).
Usage: python -m benchmarks.memory_architecture.rca.ingestion_diagnosis"""
import collections, glob, json, re, statistics as st
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

STAGE = "fx2-heldout"
rows = [json.loads(l) for l in open(RES / STAGE / "rows.jsonl", encoding="utf-8")]
M = lambda xs: round(st.mean(xs)) if xs else 0

print("== row accounting: per-session rows vs cumulative ingest-final row")
s, f = collections.Counter(), collections.Counter()
for r in rows:
    t = r["usage"]["buckets"]["total"]["total_tokens"]
    if r["phase"] == "ingest-session": s[r["arm"]] += t
    if r["phase"] == "ingest-final": f[r["arm"]] += t
print("  sum of ingest-session rows", dict(s), "| sum of ingest-final rows (cumulative, includes the drain pass)", dict(f))

print("\n== reviews (arm B)")
rev, main = [], []
for _, r, u in ib.load("B"):
    c = ib.category(r)
    d = dict(inp=u["input_tokens"], cached=(u.get("input_tokens_details") or {}).get("cached_tokens", 0), out=u["output_tokens"], chars=r.get("req_chars", 0), ts=r["ts"], msgs=r.get("req_msgs"))
    (rev if c.startswith("memory review") else main if c == "main agent" else []).append(d)
print(f"  calls {len(rev)}  input mean {M([x['inp'] for x in rev])}  cached {sum(x['cached'] for x in rev)/sum(x['inp'] for x in rev):.1%}  output mean {M([x['out'] for x in rev])} median {st.median(x['out'] for x in rev)}")
print(f"  request chars median {st.median(x['chars'] for x in rev):.0f} vs main-agent request median {st.median(x['chars'] for x in main):.0f}; request messages median {st.median(x['msgs'] for x in rev)}")
fixed = st.median(x["inp"] for x in main[:60])  # a main-agent call without much conversation approximates the fixed prefix (system prompt + 23 tool schemas)
print(f"  fixed prefix per request ~{fixed:.0f} tokens -> {len(rev)*fixed/ sum(x['inp'] for x in rev):.0%} of review input is the inherited system prompt + tool schemas")
print(f"  no-op reviews (output <= 60 tokens): {sum(x['out'] <= 60 for x in rev)} of {len(rev)}; input tokens spent on them {sum(x['inp'] for x in rev if x['out'] <= 60):,}")
outs = sorted(x['out'] for x in rev)
print(f"  output share of the top third of reviews: {sum(outs[-len(outs)//3:])/sum(outs):.0%}")
queued, ran, secs = set(), collections.Counter(), []
for fpath in glob.glob(str(RES / STAGE / "usage" / "B-*-ingest.jsonl")):
    for line in open(fpath, encoding="utf-8"):
        r = json.loads(line)
        if r.get("event") == "drain":
            for j in r.get("review_jobs_run", []):
                if "job" in j: ran[j["job"]] += 1; secs.append(j["seconds"])
for fpath in glob.glob(str(RES / STAGE / "agentlogs" / "B-*-ingest.agent.log")):
    for line in open(fpath, encoding="utf-8", errors="ignore"):
        m = re.search(r'"event": "queued", "job_id": "([0-9a-f]+)"', line)
        if m: queued.add(m.group(1))
print(f"  jobs queued {len(queued)}, run {len(ran)}, run twice {sum(v > 1 for v in ran.values())}; model calls per job {len(rev)/len(ran):.2f}; seconds per job mean {st.mean(secs):.1f}")
sessions = sum(1 for r in rows if r["phase"] == "ingest-session" and r["arm"] == "B")
print(f"  sessions {sessions}; reviews per session {len(rev)/sessions:.2f}; every review is the session-end flush (CLI cleanup queues it; the exit drain runs it)")
byf = collections.defaultdict(list)
for fpath, r, u in ib.load("B"):
    if ib.category(r).startswith("memory review"): byf[fpath].append((r["ts"], u["input_tokens"]))
early, late = [], []
for v in byf.values():
    v.sort(); n = len(v); early += [x[1] for x in v[:max(1, n // 3)]]; late += [x[1] for x in v[-max(1, n // 3):]]
print(f"  growth with session count: first third of a history's reviews {M(early)} input tokens, last third {M(late)}")

print("\n== procedural learning (arm B)")
lc = collections.Counter()
for r in rows:
    if r["phase"] == "ingest-final" and r["arm"] == "B":
        t = r["profile_stats"]["tables"].get("learning.db", {})
        for k in ("experience_refs", "learning_ledger", "procedures", "procedure_versions"): lc[k] += t.get(k, 0)
        lc["procedures_injected_calls"] += r["feature_audit"]["procedures_injected_calls"]
        lc["learning_jobs_logged"] += r["feature_audit"]["learning_jobs_logged"]
agg = collections.defaultdict(list)
for _, r, u in ib.load("B"):
    c = ib.category(r)
    if c in ("procedural learning", "other auxiliary"): agg[c].append(u)
for c, us in agg.items():
    print(f"  {c}: calls {len(us)}, tokens {sum(u['total_tokens'] for u in us):,}, mean input {M([u['input_tokens'] for u in us])}, mean output {M([u['output_tokens'] for u in us])}, cached {sum((u.get('input_tokens_details') or {}).get('cached_tokens', 0) for u in us)}")
print("  learning.db totals over 8 ingestions:", dict(lc), "| sessions", sessions)

print("\n== main agent")
for arm in "AB":
    m = [(r, u) for _, r, u in ib.load(arm) if ib.category(r) == "main agent"]
    print(f"  {arm}: calls {len(m)}, per session {len(m)/sessions:.2f}, input median {st.median(u['input_tokens'] for r, u in m):.0f}, request chars median {st.median(r['req_chars'] for r, u in m):.0f}, tools {collections.Counter(len(r['req_tools']) for r, u in m).most_common(1)}, "
          f"cached {sum((u.get('input_tokens_details') or {}).get('cached_tokens', 0) for r, u in m)/sum(u['input_tokens'] for r, u in m):.1%}, prefetch-injected calls {sum(bool(r.get('prefetch_injected')) for r, u in m)}, compact snapshot {sum(bool(r.get('compact_snapshot')) for r, u in m)}, summarizer {sum(bool(r.get('summarizer')) for r, u in m)}")
    c = collections.Counter()
    for r in rows:
        if r["phase"] == "ingest-final" and r["arm"] == arm: c.update(r["tool_names"])
    print("     tool calls:", dict(c.most_common(8)))

print("\n== memory store coverage vs success (B, questions with gold)")
pers = {(r["arm"], r["history"], r["rep"]): r["persistence"]["questions"] for r in rows if r["phase"] == "ingest-final"}
g = collections.defaultdict(lambda: [0, 0]); gold = collections.Counter()
for r in rows:
    if r["phase"] == "ingest-final" and r["arm"] == "B":
        for v in r["persistence"]["questions"].values(): gold["gold"] += v["n_gold"]; gold["in_store"] += len(v["in_memory"])
    if r["phase"] == "eval" and r["arm"] == "B" and r["evidence"]["n_gold"] > 0:
        v = pers[("B", r["history"], r["rep"])][r["qid"]]
        k = "all gold in store" if len(v["in_memory"]) == v["n_gold"] else ("some gold in store" if v["in_memory"] else "no gold in store")
        g[k][1] += 1; g[k][0] += r["success"] in (True, "True") and not r.get("private_path_access")
print("  gold tokens present in the memd store:", gold["in_store"], "of", gold["gold"], "| success by coverage:", {k: f"{a}/{b}" for k, (a, b) in g.items()})
