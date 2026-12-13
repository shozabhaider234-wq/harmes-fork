"""Matched comparison for the decoupled-storage experiment: A original Hermes, B frozen, C capacity x2, D decoupled.
Usage: python -m benchmarks.memory_architecture.rca.decoupled_summary dp1 [dp2 ...]    (stage prefixes; stages <prefix>-A..D)
Ingestion is taken from the cumulative ingest-final rows only (never added to the per-session rows); evaluation is eval + eval-warmup rows;
categories come from the HTTP-level usage tap (every request of every process). Differences are bootstrapped over (history, repetition) clusters,
because the questions of one history share one ingestion."""
import collections, json, random, statistics as st, sys
from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
from benchmarks.memory_architecture.rca.common import RES

PREFIXES = sys.argv[1:] or ["dp1"]
ARMS = [("A", "Original Hermes"), ("B", "Frozen"), ("C", "Capacity x2"), ("D", "Decoupled")]
CATS = {"A": "A retrieval", "B": "B update", "C": "C multi-session", "D": "D retention", "E": "E control", "F": "F repeated use"}
COMP = {"A1": "A", "B4": "B", "B2": "C", "D1": "D", "E1": "E", "F2": "F"}
ok = lambda r: r["success"] in (True, "True") and not r.get("private_path_access")
T = lambda r: r["usage"]["buckets"]["total"]


def rows_of(letter):
    out = []
    for p in PREFIXES:
        f = RES / f"{p}-{letter}" / "rows.jsonl"
        if f.exists():
            out += [dict(json.loads(l), _stage=f"{p}-{letter}") for l in open(f, encoding="utf-8")]
    return out


def tap_categories(letter):
    agg = collections.defaultdict(collections.Counter)
    for p in PREFIXES:
        ib.STAGE = f"{p}-{letter}"
        try:
            part = ib.table("A" if letter == "A" else "B")
        except Exception:
            continue
        for c, a in part.items():
            agg[c].update(a)
    return agg


def total(agg, *names):
    return sum(a["total"] for c, a in agg.items() if any(c.startswith(n) for n in names))


data = {}
for letter, _ in ARMS:
    rows = rows_of(letter)
    ev = [r for r in rows if r["phase"] == "eval"]
    warm = [r for r in rows if r["phase"] == "eval-warmup"]
    fin = [r for r in rows if r["phase"] == "ingest-final"]
    if not fin:
        continue
    agg = tap_categories(letter)
    tap_total = sum(a["total"] for a in agg.values())
    ing = sum(T(r)["total_tokens"] for r in fin)
    d = dict(ev=ev, warm=warm, fin=fin, agg=agg)
    d["success"] = sum(ok(r) for r in ev)
    d["n"] = len(ev)
    d["ing"] = ing
    d["ing_in"], d["ing_cached"], d["ing_out"] = (sum(T(r)[k] for r in fin) for k in ("input_tokens", "cached_tokens", "output_tokens"))
    d["eval_tokens"] = sum(T(r)["total_tokens"] for r in ev + warm)
    d["eval_in"], d["eval_cached"], d["eval_out"] = (sum(T(r)[k] for r in ev + warm) for k in ("input_tokens", "cached_tokens", "output_tokens"))
    d["total"] = ing + d["eval_tokens"]
    d["tap_check"] = f"{tap_total:,} vs {ing:,}"
    d["abst"] = sum(1 for r in ev if not ok(r) and str(r.get("detail", "")).startswith("abstained"))
    d["hist_calls"] = sum(r.get("history_tool_calls", 0) for r in ev + warm)
    d["mem_calls"] = sum(r.get("memory_tool_calls", 0) for r in ev + warm)
    d["ram"] = max([r.get("ram_peak_total_mb", 0) for r in ev + fin] or [0])
    data[letter] = d
L = [l for l, _ in ARMS if l in data]
name = dict(ARMS)


def row(label, f):
    print(f"| {label} | " + " | ".join(f(data[l]) if l in data else "" for l, _ in ARMS) + " |")


print("### Overall performance\n")
print("| Metric | " + " | ".join(n for _, n in ARMS) + " |\n|---|" + "---:|" * len(ARMS))
row("Scored objectives", lambda d: str(d["n"]))
row("Correct objectives", lambda d: f"{d['success']}/{d['n']}")
row("Accuracy", lambda d: f"{d['success'] / d['n']:.1%}")
row("Ingestion tokens", lambda d: f"{d['ing']:,}")
row("  main agent", lambda d: f"{total(d['agg'], 'main agent'):,}")
row("  background memory review", lambda d: f"{total(d['agg'], 'memory'):,}")
row("  procedural learning", lambda d: f"{total(d['agg'], 'procedural'):,}")
row("  other (title, compression, ...)", lambda d: f"{total(d['agg'], 'other', 'title', 'context'):,}")
row("Evaluation tokens (incl. warm-up sessions)", lambda d: f"{d['eval_tokens']:,}")
row("Total tokens", lambda d: f"{d['total']:,}")
row("  input / cached / uncached / output", lambda d: f"{d['ing_in'] + d['eval_in']:,} / {d['ing_cached'] + d['eval_cached']:,} / {d['ing_in'] + d['eval_in'] - d['ing_cached'] - d['eval_cached']:,} / {d['ing_out'] + d['eval_out']:,}")
row("Tokens per attempted task", lambda d: f"{d['total'] // d['n']:,}")
row("Tokens per success", lambda d: f"{d['total'] // max(1, d['success']):,}")
row("Successful tasks per million tokens", lambda d: f"{d['success'] / d['total'] * 1e6:.2f}")
row("Incorrect abstentions", lambda d: str(d["abst"]))
row("Historical-search calls (evaluation)", lambda d: str(d["hist_calls"]))
row("Memory-tool calls (evaluation)", lambda d: str(d["mem_calls"]))
row("Peak RAM, agent + daemon (MB)", lambda d: f"{d['ram']:.0f}")
row("check: tap total vs cumulative rows (ingestion)", lambda d: d["tap_check"])

print("\n### Accuracy and tokens by workload type (correct / attempted; evaluation tokens per objective)\n")
print("| Type | " + " | ".join(n for _, n in ARMS) + " |\n|---|" + "---:|" * len(ARMS))
for code, label in CATS.items():
    cells = []
    for l, _ in ARMS:
        if l not in data:
            cells.append(""); continue
        rs = [r for r in data[l]["ev"] if COMP.get(r["comp"]) == code]
        warm = [r for r in data[l]["warm"] if code == "F"]
        tok = (sum(T(r)["total_tokens"] for r in rs) + sum(T(r)["total_tokens"] for r in warm)) // max(1, len(rs))
        cells.append(f"{sum(ok(r) for r in rs)}/{len(rs)}; {tok:,} tok; hist {sum(r.get('history_tool_calls', 0) for r in rs + warm)}, mem {sum(r.get('memory_tool_calls', 0) for r in rs + warm)}")
    print(f"| {label} | " + " | ".join(cells) + " |")

print("\n### By history size (correct / attempted; total tokens per objective incl. ingestion share)\n")
print("| Size | " + " | ".join(n for _, n in ARMS) + " |\n|---|" + "---:|" * len(ARMS))
for size in ("small", "medium"):
    cells = []
    for l, _ in ARMS:
        if l not in data:
            cells.append(""); continue
        rs = [r for r in data[l]["ev"] if r["scale"] == size]
        ing = sum(T(r)["total_tokens"] for r in data[l]["fin"] if r["scale"] == size)
        evt = sum(T(r)["total_tokens"] for r in rs + [w for w in data[l]["warm"] if w["scale"] == size])
        cells.append(f"{sum(ok(r) for r in rs)}/{len(rs)}; {(ing + evt) // max(1, len(rs)):,}")
    print(f"| {size} | " + " | ".join(cells) + " |")

print("\n### Memory behavior (arms with the Rust store)\n")
print("| Metric | " + " | ".join(n for l, n in ARMS if l != "A") + " |\n|---|" + "---:|" * (len(ARMS) - 1))


def mrow(label, f):
    print(f"| {label} | " + " | ".join(f(data[l]) if l in data else "" for l, _ in ARMS if l != "A") + " |")


def tier(d, key):
    return sum(r.get("memory_tiers", {}).get(key, 0) for r in d["fin"])


mrow("Stored semantic records (4 histories x reps)", lambda d: f"{tier(d, 'standing') + tier(d, 'retrievable') + tier(d, 'user_standing') + tier(d, 'user_retrievable')}")
mrow("  standing", lambda d: str(tier(d, "standing") + tier(d, "user_standing")))
mrow("  retrievable", lambda d: str(tier(d, "retrievable") + tier(d, "user_retrievable")))
mrow("Standing characters / retrievable characters", lambda d: f"{tier(d, 'standing_chars'):,} / {tier(d, 'retrievable_chars'):,}")
mrow("Duplicate memories", lambda d: str(tier(d, "duplicates")))
mrow("Capacity-overflow proposals parked", lambda d: str(tier(d, "pending_capacity_overflow")))
mrow("Pending proposals (all kinds)", lambda d: str(tier(d, "pending_total")))
mrow("Gold facts present in the store (exact substring)", lambda d: "{}/{}".format(*[sum(x) for x in zip(*[(len(v["in_memory"]), v["n_gold"]) for f in d["fin"] for v in f["persistence"]["questions"].values()])]))
mrow("Startup snapshot tokens: mean / max", lambda d: (lambda xs: f"{st.mean(xs):.0f} / {max(xs)}" if xs else "n/a")([t for f in d["fin"] for t in f["feature_audit"].get("snapshot_tokens", [])]))
mrow("Histories keeping the single unified tool", lambda d: f"{sum(bool(f['feature_audit'].get('single_tool_surface')) for f in d['fin'])}/{len(d['fin'])}")
mrow("Gold evidence reaching the model (mean recall)", lambda d: f"{st.mean([r['evidence']['gold_recall'] for r in d['ev'] if r['evidence'].get('gold_recall') is not None]):.2f}")
mrow("Prefetch-injected requests (evaluation)", lambda d: str(sum(r["feature_audit"].get("prefetch_injected_calls", 0) for r in d["ev"])))
mrow("Review tokens per ingested history (mean)", lambda d: f"{total(d['agg'], 'memory') // max(1, len(d['fin'])):,}")
mrow("memd database bytes (mean per profile)", lambda d: f"{st.mean([f['profile_stats'].get('memd_db_bytes', 0) for f in d['fin']]):,.0f}")
mrow("RAM peak median: agent / daemon (MB)", lambda d: f"{st.median(r['ram_peak_agent_mb'] for r in d['ev']):.0f} / {st.median(r['ram_peak_daemon_mb'] for r in d['ev']):.0f}")

# paired comparison over clusters
print("\n### Paired differences, cluster bootstrap over (history, repetition), 10,000 resamples\n")
random.seed(5)


def key(r, level):
    return (r["history"],) if level == "h" else (r["history"], r["rep"])


def clusters(letter, level="hr"):
    d = data[letter]
    out = collections.defaultdict(lambda: {"s": 0, "n": 0, "tok": 0})
    for r in d["ev"]:
        c = out[key(r, level)]
        c["s"] += ok(r); c["n"] += 1; c["tok"] += T(r)["total_tokens"]
    for r in d["warm"]:
        out[key(r, level)]["tok"] += T(r)["total_tokens"]
    for r in d["fin"]:
        out[key(r, level)]["tok"] += T(r)["total_tokens"]
    return out


def boot(x, y, level="hr"):
    cx, cy = clusters(x, level), clusters(y, level)
    keys = [k for k in cx if k in cy]
    stats = []
    for _ in range(10000):
        pick = [random.choice(keys) for _ in keys]
        sx, sy = sum(cx[k]["s"] for k in pick), sum(cy[k]["s"] for k in pick)
        nx = sum(cx[k]["n"] for k in pick)
        tx, ty = sum(cx[k]["tok"] for k in pick), sum(cy[k]["tok"] for k in pick)
        stats.append(((sx - sy) / nx, (tx - ty) / max(1, nx), (tx / max(1, sx)) - (ty / max(1, sy)) if sx and sy else float("nan")))
    ci = lambda i: tuple(sorted(s[i] for s in stats if s[i] == s[i]))
    return len(keys), [(st.mean(c), c[int(.025 * len(c))], c[int(.975 * len(c))]) for c in (ci(0), ci(1), ci(2))]


print("| Pair | clusters | accuracy difference | total tokens per objective difference | tokens per success difference |\n|---|---:|---|---|---|")
for x, y in (("D", "B"), ("D", "C"), ("C", "B"), ("D", "A"), ("B", "A")):
    if x in data and y in data:
        n, (a, t, s) = boot(x, y)
        print(f"| {name[x]} - {name[y]} | {n} | {a[0]:+.1%} [{a[1]:+.1%}, {a[2]:+.1%}] | {t[0]:+,.0f} [{t[1]:+,.0f}, {t[2]:+,.0f}] | {s[0]:+,.0f} [{s[1]:+,.0f}, {s[2]:+,.0f}] |")
print("\nDiscordant objectives (only the first arm correct / only the second correct):")
for x, y in (("D", "B"), ("D", "C"), ("C", "B")):
    if x in data and y in data:
        bx = {(r["qid"], r["rep"]): ok(r) for r in data[x]["ev"]}
        by = {(r["qid"], r["rep"]): ok(r) for r in data[y]["ev"]}
        common = bx.keys() & by.keys()
        print(f"  {name[x]} vs {name[y]}: {sum(bx[k] and not by[k] for k in common)} / {sum(by[k] and not bx[k] for k in common)} of {len(common)}")


# the same comparison with ONE cluster per distinct history (repetitions of a history stay together): the honest unit of independence
print("\n### Paired differences, cluster bootstrap over DISTINCT HISTORIES (repetitions kept together), 10,000 resamples\n")
print("| Pair | clusters | accuracy difference | total tokens per objective difference | tokens per success difference |\n|---|---:|---|---|---|")
for x, y in (("D", "B"), ("D", "C"), ("C", "B"), ("D", "A"), ("B", "A")):
    if x in data and y in data:
        n, (a, t, s_) = boot(x, y, "h")
        print(f"| {name[x]} - {name[y]} | {n} | {a[0]:+.1%} [{a[1]:+.1%}, {a[2]:+.1%}] | {t[0]:+,.0f} [{t[1]:+,.0f}, {t[2]:+,.0f}] | {s_[0]:+,.0f} [{s_[1]:+,.0f}, {s_[2]:+,.0f}] |")
print("\nPer-history paired differences (rep-pooled) and the exact sign-flip test over histories (two-sided; with 4 histories the smallest possible p is 0.125):")
import itertools
for x, y in (("D", "B"), ("D", "C"), ("C", "B"), ("D", "A"), ("B", "A")):
    if x in data and y in data:
        cx, cy = clusters(x, "h"), clusters(y, "h")
        keys = sorted(k for k in cx if k in cy)
        acc = [cx[k]["s"] / cx[k]["n"] - cy[k]["s"] / cy[k]["n"] for k in keys]
        tps = [cx[k]["tok"] / max(1, cx[k]["s"]) - cy[k]["tok"] / max(1, cy[k]["s"]) for k in keys]

        def p_flip(v):
            obs = abs(sum(v))
            tot = sum(abs(sum(sg * a for sg, a in zip(signs, v))) >= obs - 1e-12 for signs in itertools.product((1, -1), repeat=len(v)))
            return tot / 2 ** len(v)
        print(f"  {name[x]} - {name[y]}: accuracy by history {[f'{a:+.0%}' for a in acc]} (p={p_flip(acc):.3f}); tokens/success by history {[f'{t:+,.0f}' for t in tps]} (p={p_flip(tps):.3f})")
