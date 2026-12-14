"""Per-request token breakdown of ingestion for the fresh held-out run, from the HTTP-level usage tap (every model request of every process,
including background threads and the exit-time drain). Usage: python -m benchmarks.memory_architecture.rca.ingestion_breakdown [stage]"""
import collections, glob, json, sys
from benchmarks.memory_architecture.rca.common import RES

STAGE = sys.argv[1] if len(sys.argv) > 1 else "fx2-heldout"


def category(r):
    if str(r.get("tname", "")).startswith("hermes-trajectory"):
        return "procedural learning"
    if r.get("rv_reconcile"):
        return "memory review (LLM reconcile)"
    if r.get("rv_combined") or r.get("rv_memory") or r.get("rv_skill"):
        return "memory/skill review (other)"
    if r.get("summarizer"):
        return "context compression"
    if r.get("title_gen"):
        return "title generation"
    if r.get("req_tools"):
        return "main agent"
    return "other auxiliary"


def load(arm, kind="ingest"):
    for f in sorted(glob.glob(str(RES / STAGE / "usage" / f"{arm}-*-{kind}.jsonl"))):
        for line in open(f, encoding="utf-8"):
            r = json.loads(line)
            u = r.get("usage")
            if not u or "input_tokens" not in u or not str(r.get("url", "")).endswith(("/responses", "/completions")):
                continue
            yield f, r, u


def table(arm):
    agg = collections.defaultdict(lambda: collections.Counter())
    for f, r, u in load(arm):
        c = category(r)
        a = agg[c]
        cached = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
        a["calls"] += 1
        a["input"] += u["input_tokens"]
        a["cached"] += cached
        a["uncached"] += u["input_tokens"] - cached
        a["output"] += u["output_tokens"]
        a["reasoning"] += (u.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
        a["total"] += u["total_tokens"]
        a["req_chars"] += r.get("req_chars", 0)
    return agg


if __name__ == "__main__":
    for arm in "AB":
        agg = table(arm)
        tot = collections.Counter()
        for a in agg.values():
            tot.update(a)
        print(f"\nARM {arm} ingestion (all histories, both repetitions) - {STAGE}")
        print(f"{'category':32s}{'calls':>7s}{'input':>12s}{'cached':>12s}{'uncached':>11s}{'output':>9s}{'total':>12s}{'in/call':>9s}")
        for c, a in sorted(agg.items(), key=lambda kv: -kv[1]["total"]):
            print(f"{c:32s}{a['calls']:7d}{a['input']:12,d}{a['cached']:12,d}{a['uncached']:11,d}{a['output']:9,d}{a['total']:12,d}{a['input'] // max(1, a['calls']):9,d}")
        print(f"{'TOTAL':32s}{tot['calls']:7d}{tot['input']:12,d}{tot['cached']:12,d}{tot['uncached']:11,d}{tot['output']:9,d}{tot['total']:12,d}")
