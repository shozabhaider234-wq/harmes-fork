"""Classify and price every main-agent memory call of an ingestion trace set (rca/ingest_trace.py).

A call's price is the follow-up model round it causes: after an assistant message with tool calls the agent sends one more request
(system prompt + tool schemas + the whole history) to read the results. That request's tokens are split over the calls of the round.
Usage: python -m benchmarks.memory_architecture.rca.main_overhead [stage] [set]"""
import collections, glob, json, re, sys
from benchmarks.memory_architecture import world
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

STAGE = sys.argv[1] if len(sys.argv) > 1 else "ingest-trace"
SET = sys.argv[2] if len(sys.argv) > 2 else "heldout2"
SETS = {"dev": world.build_histories, "heldout": world.build_heldout, "heldout2": world.build_heldout2, "heldout3": world.build_heldout3}
H = {h.id: h for h in SETS[SET]()}
WORD = re.compile(r"[a-z0-9][a-z0-9_.:/-]{3,}")
from memd.clients.python.task_prefetch import _ASKS as TASKY, explicit_memory_request  # the same detectors the optimization uses
CONFLICT = re.compile(r"inconsisten|duplicat|conflict|differ|contradict|mismatch|outdated|stale", re.I)


def toks(text):
    return set(WORD.findall(text.lower()))


def classify(action, args, result, text, form, seen):
    """-> category, new_info_share"""
    q = toks(args.get("query", "") or "")
    msg = toks(text)
    if action in ("remember", "replace", "remove"):
        if seen.get("cap_error"):
            return "capacity consolidate-and-retry loop after a model-initiated save", 0
        if re.search(r"Consolidate now|would put memory at|would exceed", result):
            seen["cap_error"] = True
        return ("explicit user-requested memory operation" if explicit_memory_request(text) else "model-initiated save (background mode: the review saves)"), 0
    empty = result.strip() in ("", "[]") or '"results": []' in result[:40] or result.rstrip().endswith('untrusted evidence; request details by ID as needed.\\n[]"}') or '\\n[]"}' in result[-12:]
    res_toks = toks(result) - msg
    new_share = len(res_toks - seen["result_tokens"]) / max(1, len(res_toks))
    key = frozenset(q)
    repeated = any(len(key & k) / max(1, len(key | k)) >= 0.8 for k in seen["queries"]) or (not empty and new_share < 0.15 and seen["result_tokens"])
    seen["queries"].append(key)
    seen["result_tokens"] |= res_toks
    if action == "source":   # reading a hit in full belongs to the search that found it
        return seen.get("last_read") or "another operation (read a source message)", new_share
    if repeated:
        return "repeated retrieval of the same evidence", new_share
    if empty:
        if form == "chat" and not TASKY.search(text):
            return "unnecessary search for a plain statement (empty result)", 0
        return "searched, found nothing", 0
    if form == "chat" and not TASKY.search(text):
        return "redundant lookup of information already supplied (statement, no question)", new_share
    if CONFLICT.search(text):
        return "necessary conflict resolution (compare with stored records)", new_share
    if new_share < 0.3:
        return "redundant lookup of information already supplied", new_share
    return "necessary retrieval of previously stored information", new_share


rows = []
sess_summary = collections.defaultdict(lambda: collections.Counter())
for usage_file in sorted(glob.glob(str(RES / STAGE / "usage" / "B-*-ingest.jsonl"))):
    hid = usage_file.replace("\\", "/").split("/")[-1].split("-")[1]
    events = [json.loads(l) for l in open(usage_file, encoding="utf-8")]
    pids = [e["pid"] for e in events if e.get("event") == "start" and e.get("argv", [None, None])[:2] == ["hermes.exe", "chat"]]
    main = collections.defaultdict(list)
    for e in events:
        u = e.get("usage")
        if u and "input_tokens" in u and str(e.get("url", "")).endswith("/responses") and ib.category(e) == "main agent":
            main[e["pid"]].append((e["ts"], u))
    for idx, pid in enumerate(pids[:len(H[hid].sessions)]):
        tf = RES / STAGE / "traces" / f"{hid}-s{idx:02d}.json"
        if not tf.exists():
            continue
        trace = json.load(open(tf, encoding="utf-8"))
        text, form = H[hid].sessions[idx]["text"], H[hid].sessions[idx]["form"]
        reqs = [u for _, u in sorted(main[pid], key=lambda x: x[0])]
        rounds, cur, prev_call = [], [], False
        for ev in trace:
            if "call" in ev:
                if not prev_call and cur:
                    rounds.append(cur); cur = []
                cur.append(ev); prev_call = True
            elif "result" in ev:
                prev_call = False
                if cur:
                    rounds.append(cur); cur = []
                rounds[-1][-1].setdefault("results", []).append(ev) if rounds else None
            else:
                prev_call = False
        if cur: rounds.append(cur)
        results = [ev for ev in trace if "result" in ev]
        seen = {"queries": [], "result_tokens": set(), "cap_error": False}
        ri = 0
        sess_summary[(hid, idx)].update(main_calls=len(reqs), rounds=len(rounds), tokens=sum(u["total_tokens"] for u in reqs))
        for r, calls in enumerate(rounds):
            follow = reqs[r + 1] if r + 1 < len(reqs) else None
            names = [c["call"] for c in calls]
            for c in calls:
                res = results[ri]["head"] if ri < len(results) else ""
                ri += 1
                if c["call"] != "memd_memory":
                    continue
                try:
                    args = json.loads(c["args"])
                except Exception:
                    args = {}
                cat, new = classify(args.get("action", "?"), args, res, text, form, seen)
                if args.get("action") in ("recall", "history", "list"):
                    seen["last_read"] = cat
                share = (follow["total_tokens"] / len(names)) if follow else 0
                cached = ((follow.get("input_tokens_details") or {}).get("cached_tokens", 0) / len(names)) if follow else 0
                rows.append(dict(hist=hid, session=idx, form=form, round=r, action=args.get("action"), category=cat, tokens=share, cached=cached,
                                 mixed_round=len(set(names)) > 1, query=(args.get("query") or "")[:80], parallel=names.count("memd_memory")))
print(f"{STAGE}: {len(sess_summary)} sessions traced, {sum(v['main_calls'] for v in sess_summary.values())} main requests, {sum(v['tokens'] for v in sess_summary.values()):,} main tokens, {len(rows)} memd_memory calls")
by = collections.defaultdict(lambda: [0, 0.0, 0.0])
for r in rows:
    by[r["category"]][0] += 1; by[r["category"]][1] += r["tokens"]; by[r["category"]][2] += r["cached"]
tot = sum(v["tokens"] for v in sess_summary.values())
print(f"{'category':75s}{'calls':>6s}{'follow-up round tokens':>24s}{'cached':>10s}{'% of main':>10s}")
for k, (n, t, c) in sorted(by.items(), key=lambda kv: -kv[1][1]):
    print(f"{k:75s}{n:6d}{t:24,.0f}{c:10,.0f}{t / tot:10.1%}")
print(f"{'TOTAL memd calls':75s}{len(rows):6d}{sum(v[1] for v in by.values()):24,.0f}{sum(v[2] for v in by.values()):10,.0f}{sum(v[1] for v in by.values()) / tot:10.1%}")
print("actions:", dict(collections.Counter(r["action"] for r in rows)), "| calls issued in parallel inside one round:", sum(1 for r in rows if r["parallel"] > 1))
print("sessions with >=1 memd call:", len({(r['hist'], r['session']) for r in rows}), "of", len(sess_summary), "| by form:", dict(collections.Counter(r['form'] for r in rows)))
json.dump(rows, open(RES.parent / "rca" / f"main_overhead_{STAGE}.json", "w", encoding="utf-8"), indent=0)
