"""Analysis of the final comparison (original Hermes vs final Team A architecture).
Usage: python -m benchmarks.memory_architecture.final_analysis [--stages final-static-r1 ...] [--out results/final-analysis]
Reads rows.jsonl and the raw per-call usage logs of every stage, reconciles totals against the raw logs, and writes markdown tables, CSVs and charts."""
from __future__ import annotations

import argparse
import collections
import csv
import itertools
import json
import random
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.memory_architecture import analyze as AZ  # noqa: E402

RES = HERE / "results"
ARMS = ("A", "B")
NAME = {"A": "Original Hermes", "B": "Final Team A"}
LABEL = {"A1": "A1 accurate retrieval", "A2": "A2 test-time learning", "A3": "A3 long-range understanding / exhaustive aggregation", "A4": "A4 conflict resolution",
         "B1": "B1 information extraction", "B2": "B2 multi-session reasoning", "B3": "B3 temporal reasoning", "B4": "B4 knowledge updates", "B5": "B5 abstention", "AG": "C agentic workflows (continual)"}
SUITE = {"A": "A MemoryAgentBench-inspired", "B": "B LongMemEval-inspired", "C": "C MemoryArena-inspired"}


def stage_list(prefixes):
    out = []
    for p in sorted(RES.glob("final-*")):
        if p.is_dir() and any(p.name.startswith(x) for x in prefixes) and (p / "rows.jsonl").exists():
            out.append(p.name)
    return out


def tokens(r, bucket="total", f="total_tokens"):
    return AZ.T(r, bucket, f)


def raw_tap_totals(stages):
    """Every model request of every process, from the HTTP-level tap, per arm (file name starts with the arm letter)."""
    agg = {a: collections.Counter() for a in ARMS}
    cats = {a: collections.defaultdict(collections.Counter) for a in ARMS}
    from benchmarks.memory_architecture.rca import ingestion_breakdown as ib
    for stg in stages:
        for f in sorted((RES / stg / "usage").glob("*.jsonl")):
            arm = f.name[0]
            if arm not in ARMS:
                continue
            for line in open(f, encoding="utf-8"):
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                u = r.get("usage")
                if not u or "input_tokens" not in u or not str(r.get("url", "")).endswith(("/responses", "/completions")):
                    continue
                cached = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
                for target in (agg[arm], cats[arm][ib.category(r)]):
                    target["calls"] += 1
                    target["input"] += u["input_tokens"]
                    target["cached"] += cached
                    target["output"] += u["output_tokens"]
                    target["total"] += u["total_tokens"]
    return agg, cats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", nargs="*", default=["final-static", "final-a2", "final-arena"])
    ap.add_argument("--out", default=str(RES / "final-analysis"))
    a = ap.parse_args()
    stages = stage_list(a.prefix)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = AZ.load(stages)
    units, ing_final, exp, drains = AZ.build_units(rows)
    reps = sorted({u["rep"] for u in units})
    md = []

    def P(s=""):
        md.append(s)
        print(s)

    # ---------------------------------------------------------------- completeness
    P(f"Stages: {', '.join(stages)}; repetitions {reps}\n")
    per_arm = {arm: [u for u in units if u["arm"] == arm] for arm in ARMS}
    infra = {arm: [r for r in rows if r.get("arm") == arm and r.get("status") in ("infra_failure", "runner_error")] for arm in ARMS}
    P("| | " + " | ".join(NAME[x] for x in ARMS) + " |\n|---|---:|---:|")
    P("| Scored objectives completed | " + " | ".join(str(len(per_arm[x])) for x in ARMS) + " |")
    P("| Rows classed as infrastructure failures (not scored, re-run) | " + " | ".join(str(len(infra[x])) for x in ARMS) + " |")

    # ---------------------------------------------------------------- tokens from rows (no double counting: cumulative ingest-final rows only)
    def row_tokens(rs):
        v = collections.Counter()
        for r in rs:
            b = (r.get("usage") or {}).get("buckets", {})
            for key, name in (("total", "total"), ("main", "main"), ("memory", "review"), ("learning", "learning"), ("other", "other")):
                v[name] += b.get(key, {}).get("total_tokens", 0) or 0
            t = b.get("total", {})
            v["input"] += t.get("input_tokens", 0) or 0
            v["cached"] += t.get("cached_tokens", 0) or 0
            v["uncached"] += t.get("uncached_input_tokens", 0) or 0
            v["output"] += t.get("output_tokens", 0) or 0
        return v

    S = {}
    for arm in ARMS:
        ing_rows = [r for r in rows if r.get("arm") == arm and r.get("phase") in ("ingest-final", "a2-experience") and AZ.ok_row(r)]
        ev_rows = [r for r in rows if r.get("arm") == arm and AZ.ok_row(r) and (r.get("phase") in ("eval", "eval-warmup", "a2-eval") or
                   (r.get("track") == "continual" and str(r.get("workflow", "")).startswith("MA-") and r.get("kind") in ("task", "followup", "unrelated", "drain")))]
        n = len(per_arm[arm])
        s = sum(u["success"] for u in per_arm[arm])
        ing, ev = row_tokens(ing_rows), row_tokens(ev_rows)
        tot = ing + ev
        S[arm] = dict(n=n, s=s, first=sum(u["first"] for u in per_arm[arm]), ing=ing, ev=ev, tot=tot, ing_rows=ing_rows, ev_rows=ev_rows)

    raw, cats = raw_tap_totals(stages)

    # ---------------------------------------------------------------- headline table
    def diff(x, y, pct=True, fmt="{:+,.0f}"):
        if x is None or y is None:
            return ""
        d = y - x
        return fmt.format(d) + (f" ({(d / x):+.1%})" if pct and x else "")

    def abst(arm):
        wrong = right = 0
        for u in per_arm[arm]:
            st_ = str(u.get("answer_state") or u.get("detail") or "")
            absd = st_.startswith("abstained")
            if u.get("abstain_type") in (None, "", "none") and absd and not u["success"]:
                wrong += 1
            if u.get("abstain_type") not in (None, "", "none") and u["success"]:
                right += 1
        return wrong, right

    ev_static = {arm: [u for u in per_arm[arm] if u["kind"] == "static" and (u.get("evidence") or {}).get("n_gold")] for arm in ARMS}

    def mean_ev(arm, key):
        xs = [u["evidence"].get(key) for u in ev_static[arm] if u["evidence"].get(key) is not None]
        return (sum(float(x) for x in xs) / len(xs)) if xs else None

    def tier(arm, key):
        fins = [r for r in S[arm]["ing_rows"] if r.get("phase") == "ingest-final" and r.get("memory_tiers")]
        return [r["memory_tiers"].get(key, 0) for r in fins]

    def mc(arm, k):
        return sum(u.get("mem_calls" if k == "mem" else "hist_calls", 0) for u in per_arm[arm])

    P("\n### Final comparison\n")
    P("| Metric | Original Hermes | Final Team A | Difference (Team A - Original) |\n|---|---:|---:|---:|")

    def line(label, fa, fb, d=None):
        P(f"| {label} | {fa} | {fb} | {d if d is not None else ''} |")
    A_, B_ = S["A"], S["B"]
    line("Scored objectives", A_["n"], B_["n"])
    line("Correct objectives", A_["s"], B_["s"], f"{B_['s'] - A_['s']:+d}")
    acc = lambda x: x["s"] / x["n"] if x["n"] else 0
    line("Overall accuracy", f"{acc(A_):.1%}", f"{acc(B_):.1%}", f"{(acc(B_) - acc(A_)) * 100:+.1f} points")
    fa = lambda x: x["first"] / x["n"] if x["n"] else 0
    line("First-attempt accuracy", f"{fa(A_):.1%}", f"{fa(B_):.1%}", f"{(fa(B_) - fa(A_)) * 100:+.1f} points")
    for key, label in (("ing", "Total ingestion / experience tokens (main agent + review + learning + other)"),):
        line(label, f"{A_['ing']['total']:,}", f"{B_['ing']['total']:,}", diff(A_["ing"]["total"], B_["ing"]["total"]))
    line("&nbsp;&nbsp;main agent (ingestion)", f"{A_['ing']['main']:,}", f"{B_['ing']['main']:,}", diff(A_["ing"]["main"], B_["ing"]["main"]))
    line("&nbsp;&nbsp;memory-review (ingestion)", f"{A_['ing']['review']:,}", f"{B_['ing']['review']:,}", diff(A_["ing"]["review"], B_["ing"]["review"], pct=False))
    line("&nbsp;&nbsp;procedural learning (ingestion)", f"{A_['ing']['learning']:,}", f"{B_['ing']['learning']:,}", diff(A_["ing"]["learning"], B_["ing"]["learning"], pct=False))
    line("&nbsp;&nbsp;other auxiliary (ingestion)", f"{A_['ing']['other']:,}", f"{B_['ing']['other']:,}", diff(A_["ing"]["other"], B_["ing"]["other"]))
    line("Memory-review tokens, all phases", f"{A_['tot']['review']:,}", f"{B_['tot']['review']:,}", diff(A_["tot"]["review"], B_["tot"]["review"], pct=False))
    line("Learning tokens, all phases", f"{A_['tot']['learning']:,}", f"{B_['tot']['learning']:,}", diff(A_["tot"]["learning"], B_["tot"]["learning"], pct=False))
    line("Evaluation tokens (static questions, A2 evaluation, arena objectives and drains)", f"{A_['ev']['total']:,}", f"{B_['ev']['total']:,}", diff(A_["ev"]["total"], B_["ev"]["total"]))
    line("Total tokens (scored rows)", f"{A_['tot']['total']:,}", f"{B_['tot']['total']:,}", diff(A_["tot"]["total"], B_["tot"]["total"]))
    line("&nbsp;&nbsp;input / cached / uncached / output", " / ".join(f"{A_['tot'][k]:,}" for k in ("input", "cached", "uncached", "output")), " / ".join(f"{B_['tot'][k]:,}" for k in ("input", "cached", "uncached", "output")))
    tpa = lambda x: x["tot"]["total"] / x["n"] if x["n"] else 0
    line("Tokens per attempted objective", f"{tpa(A_):,.0f}", f"{tpa(B_):,.0f}", diff(tpa(A_), tpa(B_)))
    tps = lambda x: x["tot"]["total"] / x["s"] if x["s"] else float("nan")
    line("Tokens per successful objective", f"{tps(A_):,.0f}", f"{tps(B_):,.0f}", diff(tps(A_), tps(B_)))
    spm = lambda x: x["s"] * 1e6 / x["tot"]["total"] if x["tot"]["total"] else 0
    line("Successful objectives per million tokens", f"{spm(A_):.2f}", f"{spm(B_):.2f}", f"{spm(B_) - spm(A_):+.2f}")
    ia, ib_ = abst("A"), abst("B")
    line("Incorrect abstentions (answerable question answered UNKNOWN)", ia[0], ib_[0], f"{ib_[0] - ia[0]:+d}")
    line("Correct abstentions (unanswerable questions)", ia[1], ib_[1], f"{ib_[1] - ia[1]:+d}")
    ga, gb = mean_ev("A", "gold_recall"), mean_ev("B", "gold_recall")
    line("Gold evidence reaching the model (mean recall, static)", f"{ga:.3f}" if ga is not None else "", f"{gb:.3f}" if gb is not None else "", f"{gb - ga:+.3f}" if ga is not None and gb is not None else "")
    ca, cb = mean_ev("A", "gold_complete"), mean_ev("B", "gold_complete")
    line("Complete evidence retrieval (all gold reached the model, static)", f"{ca:.1%}" if ca is not None else "", f"{cb:.1%}" if cb is not None else "", f"{(cb - ca) * 100:+.1f} points" if ca is not None and cb is not None else "")
    for arm_, nm in (("A", "A"), ("B", "B")):
        pass
    cov = {}
    for arm in ARMS:
        have = tot = 0
        for r in S[arm]["ing_rows"]:
            if r.get("phase") == "ingest-final" and r.get("persistence"):
                for q in r["persistence"]["questions"].values():
                    have += len(q["in_memory"])
                    tot += q["n_gold"]
        cov[arm] = (have, tot)
    line("Structured memory coverage (gold facts present in the memory store after ingestion)", f"{cov['A'][0]}/{cov['A'][1]}", f"{cov['B'][0]}/{cov['B'][1]}")
    line("Memory-tool calls", mc("A", "mem"), mc("B", "mem"))
    line("Historical-search calls", mc("A", "hist"), mc("B", "hist"))
    rams = {arm: [u["ram"] for u in per_arm[arm] if u.get("ram")] for arm in ARMS}
    line("Peak RAM during runs, agent + daemon (median / max MB)", f"{st.median(rams['A']):.0f} / {max(rams['A']):.0f}" if rams["A"] else "", f"{st.median(rams['B']):.0f} / {max(rams['B']):.0f}" if rams["B"] else "")
    line("Successful concurrent agents (RAM test)", "see results/final-ram", "see results/final-ram")

    # ---------------------------------------------------------------- reconciliation
    P("\n### Token reconciliation against the raw per-call logs\n")
    P("| | Original Hermes | Final Team A |\n|---|---:|---:|")
    P("| Raw per-call tap total (every request of every process, incl. infrastructure retries) | " + " | ".join(f"{raw[x]['total']:,}" for x in ARMS) + " |")
    P("| Scored rows total (ingest-final cumulative + evaluation rows) | " + " | ".join(f"{S[x]['tot']['total']:,}" for x in ARMS) + " |")
    P("| Difference (infrastructure retries and discarded partial ingestions) | " + " | ".join(f"{raw[x]['total'] - S[x]['tot']['total']:,}" for x in ARMS) + " |")
    disc = collections.Counter()
    for stg in stages:
        d = RES / stg / "rows-discarded.jsonl"
        if d.exists():
            for line in d.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                disc[r.get("arm")] += tokens(r) if r.get("usage") else 0
    P("| Tokens of discarded interrupted ingestions and requeued workflows (spent, not scored, not in the totals above) | " + " | ".join(f"{disc[x]:,}" for x in ARMS) + " |")
    P("| Raw tap request count | " + " | ".join(f"{raw[x]['calls']:,}" for x in ARMS) + " |")
    P("\nRaw-tap categories (all phases):\n")
    allc = sorted({c for x in ARMS for c in cats[x]})
    P("| Category | Original Hermes | Final Team A |\n|---|---:|---:|")
    for c in allc:
        P(f"| {c} | " + " | ".join(f"{cats[x][c]['total']:,} ({cats[x][c]['calls']:,} calls)" for x in ARMS) + " |")

    # ---------------------------------------------------------------- per suite / competency
    def block(title, groups):
        P(f"\n### {title}\n")
        P("| Group | n | Original correct | Team A correct | Original first-attempt | Team A first-attempt | Original tokens/success | Team A tokens/success | Original eval tokens/obj | Team A eval tokens/obj |\n|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for label, filt in groups:
            cells = {}
            for arm in ARMS:
                us = [u for u in per_arm[arm] if filt(u)]
                n = len(us)
                s = sum(u["success"] for u in us)
                tok = sum(AZ.cost(u)["total"] for u in us)
                ev = sum(AZ.cost(u, with_ing=False)["total"] for u in us)
                cells[arm] = (n, s, sum(u["first"] for u in us), tok / s if s else float("nan"), ev / n if n else float("nan"))
            P(f"| {label} | {cells['A'][0]}/{cells['B'][0]} | {cells['A'][1]}/{cells['A'][0]} | {cells['B'][1]}/{cells['B'][0]} | {cells['A'][2]} | {cells['B'][2]} | {cells['A'][3]:,.0f} | {cells['B'][3]:,.0f} | {cells['A'][4]:,.0f} | {cells['B'][4]:,.0f} |")
    block("By benchmark-inspired suite", [(SUITE[k], (lambda u, k=k: u["suite"] == k)) for k in "ABC"])
    block("By competency", [(LABEL[c], (lambda u, c=c: u["comp"] == c)) for c in LABEL])
    block("By history size (static suites)", [(f"{sc} histories", (lambda u, sc=sc: u["kind"] == "static" and u["scale"] == sc)) for sc in ("small", "medium", "large")])
    block("By evidence position (static suites)", [(f"evidence {pos}", (lambda u, pos=pos: u["kind"] == "static" and AZ.evidence_dist(u) == pos)) for pos in ("early", "mid", "late")])
    block("By repetition", [(f"repetition {r}", (lambda u, r=r: u["rep"] == r)) for r in reps])

    # ---------------------------------------------------------------- workflows
    P("\n### Continual agentic workflows (suite C)\n")
    P("| Workflow | Original objectives ok / first-attempt / workflows fully completed | Team A objectives ok / first-attempt / workflows fully completed |\n|---|---|---|")
    for wf in sorted({u["cluster"] for u in units if u["kind"] == "arena"}):
        cell = []
        for arm in ARMS:
            us = [u for u in per_arm[arm] if u["kind"] == "arena" and u["cluster"] == wf]
            byrep = collections.defaultdict(list)
            for u in us:
                byrep[u["rep"]].append(u["success"])
            done = sum(all(v) and len(v) >= 6 for v in byrep.values())
            cell.append(f"{sum(u['success'] for u in us)}/{len(us)} / {sum(u['first'] for u in us)} / {done} of {len(byrep)}")
        P(f"| {wf} | {cell[0]} | {cell[1]} |")

    # ---------------------------------------------------------------- memory behaviour of team A
    P("\n### Final Team A memory behaviour\n")
    fins = [r for r in S["B"]["ing_rows"] if r.get("phase") == "ingest-final"]
    fa_ = [(r.get("feature_audit") or {}) for r in fins]
    evB = [r for r in rows if r.get("arm") == "B" and r.get("phase") == "eval" and AZ.ok_row(r)]
    snaps = [t for r in evB for t in ((r.get("feature_audit") or {}).get("snapshot_tokens") or [])] or [t for f in fa_ for t in (f.get("snapshot_tokens") or [])]
    P("| Metric | Value |\n|---|---|")
    P(f"| Histories ingested (arm B) | {len(fins)} |")
    P(f"| Standing semantic records / retrievable records (sum over ingested profiles) | {sum(tier('B', 'standing'))} / {sum(tier('B', 'retrievable'))} |")
    P(f"| Standing characters / retrievable characters | {sum(tier('B', 'standing_chars')):,} / {sum(tier('B', 'retrievable_chars')):,} |")
    P(f"| User records standing / retrievable | {sum(tier('B', 'user_standing'))} / {sum(tier('B', 'user_retrievable'))} |")
    P(f"| Episodic records | {sum(tier('B', 'episodic'))} |")
    P(f"| Capacity-overflow proposals parked (must be 0 with decoupled storage) | {sum(tier('B', 'pending_capacity_overflow'))} |")
    P(f"| All pending proposals | {sum(tier('B', 'pending_total'))} |")
    P(f"| Duplicate memories | {sum(tier('B', 'duplicates'))} |")
    if snaps:
        P(f"| Startup snapshot tokens: mean / median / max | {st.mean(snaps):.0f} / {st.median(snaps):.0f} / {max(snaps)} |")
    P(f"| Histories whose snapshots all kept the unified single tool | {sum(1 for f in fa_ if f.get('single_tool_surface'))}/{len(fa_)} |")
    P(f"| Degraded-memory events logged (provider/daemon problems) | {sum(f.get('degraded_events', 0) for f in fa_)} |")
    pre = sum((r.get("usage") or {}).get("prefetch_injected_calls", 0) for r in S["B"]["ev_rows"])
    proc = sum((r.get("usage") or {}).get("procedures_injected_calls", 0) for r in S["B"]["ev_rows"] + S["B"]["ing_rows"])
    P(f"| Requests with prefetch memory injected (evaluation) | {pre} |")
    P(f"| Requests with learned procedures injected | {proc} |")
    P(f"| Procedural-learning tokens | {S['B']['tot']['learning']:,} |")

    # ---------------------------------------------------------------- statistics
    P("\n### Matched statistical comparison (clusters keep repetitions of the same underlying history/task/workflow together)\n")
    clusters = collections.defaultdict(lambda: {a_: {"s": 0, "n": 0, "first": 0, "tok": 0.0} for a_ in ARMS})
    for u in units:
        c = clusters[(u["kind"], u["cluster"])][u["arm"]]
        c["s"] += u["success"]
        c["first"] += u["first"]
        c["n"] += 1
        c["tok"] += AZ.cost(u)["total"]
    keys = [k for k, v in clusters.items() if v["A"]["n"] and v["B"]["n"]]
    P(f"Clusters with both arms: {len(keys)} ({collections.Counter(k[0] for k in keys)}); objective executions per arm: {sum(clusters[k]['A']['n'] for k in keys)} / {sum(clusters[k]['B']['n'] for k in keys)}.\n")
    random.seed(11)

    def stats_of(pick):
        sA = sum(clusters[k]["A"]["s"] for k in pick)
        sB = sum(clusters[k]["B"]["s"] for k in pick)
        nA = sum(clusters[k]["A"]["n"] for k in pick)
        nB = sum(clusters[k]["B"]["n"] for k in pick)
        tA = sum(clusters[k]["A"]["tok"] for k in pick)
        tB = sum(clusters[k]["B"]["tok"] for k in pick)
        return (sB / nB - sA / nA, (tB / nB - tA / nA), (tB / sB - tA / sA) if sA and sB else float("nan"))

    def ci(values):
        v = sorted(x for x in values if x == x)
        return (v[int(.025 * len(v))], v[int(.975 * len(v))]) if v else (float("nan"), float("nan"))

    def analyse(sub, label):
        if len(sub) < 2:
            return
        point = stats_of(sub)
        boots = [stats_of([random.choice(sub) for _ in sub]) for _ in range(10000)]
        lo, hi = zip(*[ci([b[i] for b in boots]) for i in range(3)]) if False else (None, None)
        cis = [ci([b[i] for b in boots]) for i in range(3)]
        per_acc = [clusters[k]["B"]["s"] / clusters[k]["B"]["n"] - clusters[k]["A"]["s"] / clusters[k]["A"]["n"] for k in sub]
        per_tps = [(clusters[k]["B"]["tok"] / clusters[k]["B"]["s"] if clusters[k]["B"]["s"] else float("nan")) - (clusters[k]["A"]["tok"] / clusters[k]["A"]["s"] if clusters[k]["A"]["s"] else float("nan")) for k in sub]

        def flip(v):
            v = [x for x in v if x == x]
            if not v or len(v) > 20:
                return float("nan")
            obs = abs(sum(v))
            return sum(abs(sum(sg * x for sg, x in zip(signs, v))) >= obs - 1e-9 for signs in itertools.product((1, -1), repeat=len(v))) / 2 ** len(v)
        P(f"| {label} | {len(sub)} | {point[0] * 100:+.1f} [{cis[0][0] * 100:+.1f}, {cis[0][1] * 100:+.1f}] | {sum(1 for x in per_acc if x > 0)}+ / {sum(1 for x in per_acc if x < 0)}- of {len(sub)} (p={flip(per_acc):.3f}) | "
          f"{point[1]:+,.0f} [{cis[1][0]:+,.0f}, {cis[1][1]:+,.0f}] | {point[2]:+,.0f} [{cis[2][0]:+,.0f}, {cis[2][1]:+,.0f}] | {sum(1 for x in per_tps if x < 0)}- / {sum(1 for x in per_tps if x > 0)}+ (p={flip(per_tps):.3f}) |")
    P("| Scope | clusters | accuracy difference, points [95% cluster bootstrap] | clusters favouring Team A (+) / Original (-), exact sign-flip p | total tokens per objective, difference [95%] | tokens per success, difference [95%] | clusters with fewer tokens per success for Team A, exact sign-flip p |\n|---|---:|---|---|---|---|---|")
    analyse(keys, "all suites")
    for kind, nm in (("static", "static histories (suites A1/A3/A4 and B)"), ("a2", "A2 test-time-learning tasks"), ("arena", "arena workflows")):
        analyse([k for k in keys if k[0] == kind], nm)
    P("\nThe bootstrap resamples whole clusters, so it already treats repetitions of one history as one unit. With 4 to 16 clusters the percentile intervals are optimistic; the exact sign-flip p-value over clusters has a floor of 2/2^k for k clusters and is the more conservative statement.")
    pairs = AZ.pair(units)
    b = sum(1 for x, y in pairs if x["success"] and not y["success"])
    c = sum(1 for x, y in pairs if y["success"] and not x["success"])
    P(f"\nDiscordant objective pairs (ignoring dependence, for reference only): Original only {b}, Team A only {c}, of {len(pairs)} matched; exact McNemar p = {AZ.mcnemar_exact(b, c):.3f}.")

    # ---------------------------------------------------------------- failures
    P("\n### Failed objectives\n")
    P("| Arm | Objective | Rep | State | Detail |\n|---|---|---:|---|---|")
    for arm in ARMS:
        for u in per_arm[arm]:
            if not u["success"]:
                P(f"| {arm} | {u['id']} | {u['rep']} | {u.get('answer_state') or u.get('status')} | {str(u.get('detail'))[:90].replace('|', '/')} |")

    (out / "final-analysis.md").write_text("\n".join(md), encoding="utf-8")
    with open(out / "units.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["arm", "kind", "suite", "comp", "cluster", "rep", "id", "success", "first_attempt", "own_tokens", "amortized_ingestion_tokens", "memory_tool_calls", "history_calls", "gold_recall", "ram_mb"])
        for u in units:
            w.writerow([u["arm"], u["kind"], u["suite"], u["comp"], u["cluster"], u["rep"], u["id"], int(u["success"]), int(u["first"]), round(u["own"].get("total", 0)),
                        round(u["amort_ing"].get("total", 0)), u.get("mem_calls", 0), u.get("hist_calls", 0), (u.get("evidence") or {}).get("gold_recall"), u.get("ram")])
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 3, figsize=(15, 4))
        labs = [c for c in LABEL if any(u["comp"] == c for u in units)]
        for j, arm in enumerate(ARMS):
            vals = [sum(u["success"] for u in per_arm[arm] if u["comp"] == c) / max(1, sum(1 for u in per_arm[arm] if u["comp"] == c)) for c in labs]
            ax[0].bar([i + 0.4 * j for i in range(len(labs))], vals, width=0.4, label=NAME[arm])
        ax[0].set_xticks([i + 0.2 for i in range(len(labs))])
        ax[0].set_xticklabels(labs)
        ax[0].set_title("Accuracy by competency")
        ax[0].legend()
        for j, arm in enumerate(ARMS):
            parts = [S[arm]["ing"]["total"], S[arm]["ev"]["total"]]
            ax[1].bar([j], [parts[0] / 1e6], label="ingestion" if j == 0 else None, color="#4c78a8")
            ax[1].bar([j], [parts[1] / 1e6], bottom=[parts[0] / 1e6], label="evaluation" if j == 0 else None, color="#f58518")
        ax[1].set_xticks([0, 1])
        ax[1].set_xticklabels([NAME[x] for x in ARMS])
        ax[1].set_title("Total tokens (millions)")
        ax[1].legend()
        ax[2].bar([0, 1], [tps(A_) / 1e3, tps(B_) / 1e3], color=["#888", "#4c78a8"])
        ax[2].set_xticks([0, 1])
        ax[2].set_xticklabels([NAME[x] for x in ARMS])
        ax[2].set_title("Tokens per successful objective (thousands)")
        fig.tight_layout()
        fig.savefig(out / "summary.png", dpi=130)
    except Exception as exc:  # charts are optional
        print("chart skipped:", exc)


if __name__ == "__main__":
    main()
