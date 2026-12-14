"""Frozen architecture vs selector correction vs larger standing-memory capacity on fresh V1-V4. Usage: python -m benchmarks.memory_architecture.rca.capacity_summary"""
import collections, json, statistics as st
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

ARMS = [("frozen (2,200 / 1,375)", "fx7-v-frozen"), ("+ review_statements: broad", "fx7-v-broad"), ("capacity x2", "fx7-v-cap2"), ("capacity x10", "fx7-v-cap10")]
ok = lambda r: r["success"] in (True, "True") and not r.get("private_path_access")
cols, out = [a[0] for a in ARMS], collections.defaultdict(dict)
for label, stage in ARMS:
    rows = [json.loads(l) for l in open(RES / stage / "rows.jsonl", encoding="utf-8")]
    ev = [r for r in rows if r["phase"] == "eval" and r["arm"] == "B"]
    fin = [r for r in rows if r["phase"] == "ingest-final" and r["arm"] == "B"]
    ib.STAGE = stage
    agg = ib.table("B")
    main = agg.get("main agent", collections.Counter())
    rev = sum(a["total"] for c, a in agg.items() if c.startswith("memory review")); revn = sum(a["calls"] for c, a in agg.items() if c.startswith("memory review"))
    learn = sum(agg.get(c, collections.Counter())["total"] for c in ("procedural learning", "other auxiliary"))
    ing = sum(r["usage"]["buckets"]["total"]["total_tokens"] for r in fin); evt = sum(r["usage"]["buckets"]["total"]["total_tokens"] for r in ev)
    s = sum(ok(r) for r in ev)
    g = [r["evidence"]["gold_recall"] for r in ev if r["evidence"].get("gold_recall") is not None]
    cov = sum(len(v["in_memory"]) for f in fin for v in f["persistence"]["questions"].values()); n = sum(v["n_gold"] for f in fin for v in f["persistence"]["questions"].values())
    snaps = collections.Counter(m for f in fin for m in f["feature_audit"].get("snapshot_methods", []))
    single = sum(bool(f["feature_audit"].get("single_tool_surface")) for f in fin)
    tools = collections.Counter(); [tools.update(f["tool_names"]) for f in fin]
    d = out
    d["correct"][label] = f"{s}/{len(ev)}"
    d["ingestion tokens"][label] = f"{ing:,}"; d["  main agent (rounds)"][label] = f"{main['total']:,} ({main['calls']})"; d["  memory review (calls)"][label] = f"{rev:,} ({revn})"
    d["  learning + outcome"][label] = f"{learn:,}"; d["evaluation tokens"][label] = f"{evt:,}"; d["total tokens"][label] = f"{ing + evt:,}"; d["tokens per success"][label] = f"{(ing + evt) // max(1, s):,}"
    d["uncached input (ingestion)"][label] = f"{sum(a['uncached'] for a in agg.values()):,}"
    d["store coverage (gold tokens)"][label] = f"{cov}/{n}"; d["gold reached model"][label] = f"{sum(g)/len(g):.2f}"
    d["incorrect abstentions"][label] = str(sum(1 for r in ev if not ok(r) and str(r.get("detail", "")).startswith("abstained") and r.get("abstain_type") != "unanswerable"))
    d["updates (B4)"][label] = f"{sum(ok(r) for r in ev if r['comp']=='B4')}/{sum(1 for r in ev if r['comp']=='B4')}"
    d["history searches + memory calls (eval)"][label] = str(sum(r.get('memory_tool_calls', 0) + r.get('history_tool_calls', 0) for r in ev))
    d["memd_memory calls (ingestion)"][label] = str(tools.get("memd_memory", 0)); d["native `memory` tool calls (ingestion)"][label] = str(tools.get("memory", 0))
    d["snapshots: single-tool (memd-only) / other"][label] = f"{sum(v for k, v in snaps.items() if 'memd-only' in k)} / {sum(v for k, v in snaps.items() if 'memd-only' not in k)}"
    d["memd DB bytes (4 profiles)"][label] = f"{sum(f['profile_stats'].get('memd_db_bytes', 0) for f in fin):,}"
    d["agent RAM peak, median MB"][label] = f"{st.median(r['ram_peak_agent_mb'] for r in ev):.0f}"; d["daemon RAM peak, median MB"][label] = f"{st.median(r['ram_peak_daemon_mb'] for r in ev):.0f}"
print("| metric | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols))
for k, v in out.items(): print(f"| {k} | " + " | ".join(v.get(c, "") for c in cols) + " |")
