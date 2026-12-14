"""Aggregate raw rows (results/<stage>/rows.jsonl) into CSVs, charts and a machine-readable summary. Pure standard library + numpy/matplotlib.
usage: python analyze.py --stages t1-rep1 t1-rep2 t1-rep3 --track independent --out results/analysis-t1
       python analyze.py --stages t2-rep1 ... --track continual --out results/analysis-t2
Eligibility: rows with status infra_failure / runner_error are reported but excluded from success-rate denominators ("eligible" = success|failure|timeout|
success_first|success_after_feedback). Their tokens still count in totals. Nothing else is excluded."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARMS = ("A", "B")
NAMES = {"A": "Original Hermes", "B": "Our complete architecture"}
CATS = ["polyglot", "swe", "gaia", "terminal", "longcot", "oolong"]
CATNAME = {"polyglot": "Polyglot-inspired", "swe": "SWE-bench-inspired", "gaia": "GAIA-inspired", "terminal": "Terminal-Bench-inspired", "longcot": "LongCoT-inspired", "oolong": "OOLONG-inspired"}
ELIGIBLE = {"success", "failure", "timeout", "success_first", "success_after_feedback"}


def load(stages, track):
    rows = []
    for st in stages:
        p = HERE / "results" / st / "rows.jsonl"
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("track") == track and not r.get("dev"):
                r["_stage"] = st
                rows.append(r)
    return rows


def tok(r, bucket="total", field="total_tokens"):
    return (((r.get("usage") or {}).get("buckets") or {}).get(bucket) or {}).get(field, 0) or 0


def calls(r, bucket="total"):
    return tok(r, bucket, "calls")


def is_success(r):
    return bool(r.get("success"))


def eligible(r):
    return r.get("status") in ELIGIBLE


def mcnemar_exact(b, c):
    """Two-sided exact McNemar (sign test) on discordant pairs b (A only) and c (B only)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n * 2
    return min(1.0, p)


def boot_ci(values_by_cluster, stat, iters=4000, seed=1):
    """Cluster bootstrap: resample clusters (tasks / workflows) with replacement; values_by_cluster: list of lists."""
    rnd = random.Random(seed)
    n = len(values_by_cluster)
    if n == 0:
        return (None, None)
    est = []
    for _ in range(iters):
        samp = [values_by_cluster[rnd.randrange(n)] for _ in range(n)]
        est.append(stat(samp))
    est.sort()
    return (est[int(0.025 * iters)], est[int(0.975 * iters) - 1])


def summarize_arm(rows):
    el = [r for r in rows if eligible(r)]
    succ = [r for r in el if is_success(r)]
    out = {"runs": len(rows), "eligible": len(el), "success": len(succ), "failed": len(el) - len(succ),
           "infra_or_runner_failures": len(rows) - len(el)}
    out["success_rate"] = len(succ) / len(el) if el else None
    if any("first_attempt_success" in r for r in rows):
        out["first_attempt_success"] = sum(bool(r.get("first_attempt_success")) for r in el)
        out["success_after_feedback_only"] = sum(r.get("status") == "success_after_feedback" for r in el)
    else:
        out["first_attempt_success"] = len(succ)
    for name, b, f in (("input_tokens", "total", "input_tokens"), ("cached_tokens", "total", "cached_tokens"), ("uncached_input_tokens", "total", "uncached_input_tokens"),
                       ("output_tokens", "total", "output_tokens"), ("reasoning_tokens", "total", "reasoning_tokens"), ("total_tokens", "total", "total_tokens"),
                       ("main_tokens", "main", "total_tokens"), ("memory_tokens", "memory", "total_tokens"), ("learning_tokens", "learning", "total_tokens"),
                       ("other_tokens", "other", "total_tokens"), ("model_calls", "total", "calls"), ("main_uncached", "main", "uncached_input_tokens"),
                       ("memory_uncached", "memory", "uncached_input_tokens"), ("learning_uncached", "learning", "uncached_input_tokens"),
                       ("memory_calls", "memory", "calls"), ("learning_calls", "learning", "calls")):
        out[name] = sum(tok(r, b, f) for r in rows)
    out["tool_calls"] = sum(r.get("tool_calls", 0) or 0 for r in rows)
    out["wall_s"] = round(sum(r.get("wall_s", 0) or 0 for r in rows), 1)
    out["agent_elapsed_s"] = round(sum(r.get("agent_elapsed_s", 0) or 0 for r in rows), 1)
    out["retry_attempts"] = sum(r.get("retry_attempts", 0) or 0 for r in rows)
    out["http_errors"] = sum((r.get("usage") or {}).get("http_errors", 0) or 0 for r in rows)
    out["tokens_per_attempted"] = out["total_tokens"] / len(el) if el else None
    out["tokens_per_success"] = out["total_tokens"] / len(succ) if succ else None
    out["uncached_per_success"] = out["uncached_input_tokens"] / len(succ) if succ else None
    out["success_per_million_tokens"] = len(succ) * 1e6 / out["total_tokens"] if out["total_tokens"] else None
    out["time_per_success_s"] = out["wall_s"] / len(succ) if succ else None
    ts = [tok(r) for r in succ]
    tf = [tok(r) for r in el if not is_success(r)]
    out["median_tokens_success"] = statistics.median(ts) if ts else None
    out["median_tokens_failed"] = statistics.median(tf) if tf else None
    lat = [r.get("agent_elapsed_s", 0) for r in rows if r.get("agent_elapsed_s")]
    out["latency_median_s"] = statistics.median(lat) if lat else None
    out["latency_max_s"] = max(lat) if lat else None
    ram = [r.get("ram_peak_total_mb", 0) for r in rows if r.get("ram_peak_total_mb")]
    out["ram_peak_total_mb_max"] = max(ram) if ram else None
    out["ram_peak_total_mb_median"] = statistics.median(ram) if ram else None
    out["ram_peak_daemon_mb_max"] = max([r.get("ram_peak_daemon_mb", 0) for r in rows] or [0])
    out["tokens_missing_calls"] = sum(tok(r, "total", "usage_missing_calls") for r in rows)
    out["integrity_flags"] = {"model_mismatch": sum(1 for r in rows if r.get("model_ok") is False), "private_path_access": sum(bool(r.get("private_path_access")) for r in rows),
                              "timed_out": sum(bool(r.get("timed_out")) for r in rows)}
    return out


def key_of(r):
    return (r.get("task"), r.get("rep"))


def paired(rows):
    """Pair A/B per (task, rep). Returns list of dicts with both rows."""
    by = defaultdict(dict)
    for r in rows:
        by[key_of(r)][r["arm"]] = r
    return [{"task": k[0], "rep": k[1], "A": v["A"], "B": v["B"]} for k, v in by.items() if "A" in v and "B" in v and eligible(v["A"]) and eligible(v["B"])]


def paired_stats(pairs):
    b = sum(1 for p in pairs if is_success(p["A"]) and not is_success(p["B"]))
    c = sum(1 for p in pairs if is_success(p["B"]) and not is_success(p["A"]))
    both = sum(1 for p in pairs if is_success(p["A"]) and is_success(p["B"]))
    neither = len(pairs) - b - c - both
    by_task = defaultdict(list)
    for p in pairs:
        by_task[p["task"]].append(p)
    succ_diff = [[(1 if is_success(p["B"]) else 0) - (1 if is_success(p["A"]) else 0) for p in v] for v in by_task.values()]
    tok_diff = [[tok(p["B"]) - tok(p["A"]) for p in v] for v in by_task.values()]
    tok_ratio = [[(tok(p["B"]), tok(p["A"])) for p in v] for v in by_task.values()]
    mean = lambda cl: sum(sum(x) for x in cl) / max(1, sum(len(x) for x in cl))
    ratio = lambda cl: (sum(b_ for x in cl for b_, a_ in x) / max(1, sum(a_ for x in cl for b_, a_ in x)))
    out = {"pairs": len(pairs), "both_success": both, "only_A": b, "only_B": c, "neither": neither, "mcnemar_exact_p": mcnemar_exact(b, c),
           "mean_success_diff_B_minus_A": mean(succ_diff), "success_diff_ci95": boot_ci(succ_diff, mean),
           "mean_token_diff_B_minus_A": mean(tok_diff), "token_diff_ci95": boot_ci(tok_diff, mean),
           "token_ratio_B_over_A": ratio(tok_ratio), "token_ratio_ci95": boot_ci(tok_ratio, ratio)}
    both_pairs = [p for p in pairs if is_success(p["A"]) and is_success(p["B"])]
    if both_pairs:
        out["both_success_median_tokens_A"] = statistics.median(tok(p["A"]) for p in both_pairs)
        out["both_success_median_tokens_B"] = statistics.median(tok(p["B"]) for p in both_pairs)
        out["both_success_total_tokens_A"] = sum(tok(p["A"]) for p in both_pairs)
        out["both_success_total_tokens_B"] = sum(tok(p["B"]) for p in both_pairs)
    return out


def pct(x, d=1):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def fnum(x, d=0):
    return "n/a" if x is None else (f"{x:,.{d}f}")


def write_csv(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([r.get(c, "") for c in cols])


def per_run_rows(rows):
    out = []
    for r in rows:
        u = r.get("usage") or {}
        b = u.get("buckets") or {}
        out.append({"stage": r.get("_stage"), "track": r.get("track"), "workflow": r.get("workflow", ""), "position": r.get("position", ""), "task": r.get("task"), "category": r.get("category", r.get("kind", "")),
                    "difficulty": r.get("difficulty", ""), "arm": r.get("arm"), "rep": r.get("rep"), "status": r.get("status"), "success": int(bool(r.get("success"))),
                    "first_attempt_success": r.get("first_attempt_success", ""), "detail": (r.get("detail") or "")[:160].replace("\n", " "),
                    "total_tokens": tok(r), "input_tokens": tok(r, "total", "input_tokens"), "cached_tokens": tok(r, "total", "cached_tokens"), "uncached_input_tokens": tok(r, "total", "uncached_input_tokens"),
                    "output_tokens": tok(r, "total", "output_tokens"), "reasoning_tokens": tok(r, "total", "reasoning_tokens"), "main_tokens": tok(r, "main"), "memory_tokens": tok(r, "memory"),
                    "learning_tokens": tok(r, "learning"), "other_tokens": tok(r, "other"), "model_calls": calls(r), "memory_calls": calls(r, "memory"), "learning_calls": calls(r, "learning"),
                    "tool_calls": r.get("tool_calls", ""), "wall_s": r.get("wall_s", ""), "agent_elapsed_s": r.get("agent_elapsed_s", ""), "ram_peak_total_mb": r.get("ram_peak_total_mb", ""),
                    "ram_peak_daemon_mb": r.get("ram_peak_daemon_mb", ""), "procedures_injected_calls": u.get("procedures_injected_calls", ""), "prefetch_injected_calls": u.get("prefetch_injected_calls", ""),
                    "retry_attempts": r.get("retry_attempts", ""), "timed_out": r.get("timed_out", ""), "model_ok": r.get("model_ok", "")})
    return out


PER_RUN_COLS = ["stage", "track", "workflow", "position", "task", "category", "difficulty", "arm", "rep", "status", "success", "first_attempt_success", "detail", "total_tokens", "input_tokens", "cached_tokens",
                "uncached_input_tokens", "output_tokens", "reasoning_tokens", "main_tokens", "memory_tokens", "learning_tokens", "other_tokens", "model_calls", "memory_calls", "learning_calls", "tool_calls",
                "wall_s", "agent_elapsed_s", "ram_peak_total_mb", "ram_peak_daemon_mb", "procedures_injected_calls", "prefetch_injected_calls", "retry_attempts", "timed_out", "model_ok"]


def charts_t1(rows, out):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return []
    made = []
    cats = [c for c in CATS if any(r.get("category") == c for r in rows)]
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for i, arm in enumerate(ARMS):
        sr = []
        tk = []
        for c in cats:
            rr = [r for r in rows if r["arm"] == arm and r.get("category") == c and eligible(r)]
            sr.append(100 * sum(is_success(r) for r in rr) / len(rr) if rr else 0)
            tk.append(sum(tok(r) for r in rr) / max(1, len(rr)) / 1000)
        x = [j + (-0.2 if i == 0 else 0.2) for j in range(len(cats))]
        ax[0].bar(x, sr, 0.4, label=NAMES[arm])
        ax[1].bar(x, tk, 0.4, label=NAMES[arm])
    for a, t in zip(ax, ("Success rate by category (%)", "Mean total tokens per run (thousands)")):
        a.set_xticks(range(len(cats)))
        a.set_xticklabels([CATNAME[c].split("-")[0] for c in cats], rotation=20)
        a.set_title(t)
    ax[0].legend()
    fig.tight_layout()
    p = out / "t1_category.png"
    fig.savefig(p, dpi=130)
    plt.close(fig)
    made.append(p.name)
    return made


def charts_t2(rows, out):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return []
    made = []
    obj = [r for r in rows if r.get("kind") != "drain" and r.get("position") in range(1, 7)]
    fig, ax = plt.subplots(2, 2, figsize=(11, 8))
    for arm in ARMS:
        pos = range(1, 7)
        sr, tk = [], []
        cum_s, cum_t, cum_tps = defaultdict(list), defaultdict(list), defaultdict(list)
        for p in pos:
            rr = [r for r in obj if r["arm"] == arm and r["position"] == p and eligible(r)]
            sr.append(100 * sum(is_success(r) for r in rr) / len(rr) if rr else None)
            tk.append(sum(tok(r) for r in rr) / len(rr) / 1000 if rr else None)
        ax[0][0].plot(list(pos), sr, marker="o", label=NAMES[arm])
        ax[0][1].plot(list(pos), tk, marker="o", label=NAMES[arm])
        # cumulative within workflow-rep, then averaged
        wfs = sorted({(r["workflow"], r["rep"]) for r in obj if r["arm"] == arm})
        cs, ct, cp = [0] * 6, [0] * 6, [0] * 6
        for wf in wfs:
            s = t = 0
            for p in range(1, 7):
                rr = [r for r in obj if r["arm"] == arm and (r["workflow"], r["rep"]) == wf and r["position"] == p]
                s += sum(is_success(r) for r in rr)
                t += sum(tok(r) for r in rr)
                cs[p - 1] += s
                ct[p - 1] += t
        n = max(1, len(wfs))
        ax[1][0].plot(list(range(1, 7)), [x / n for x in cs], marker="o", label=NAMES[arm])
        ax[1][1].plot(list(range(1, 7)), [(ct[i] / max(1, cs[i])) / 1000 if cs[i] else None for i in range(6)], marker="o", label=NAMES[arm])
    titles = ("Success rate by objective position (%)", "Mean tokens per objective (thousands)", "Cumulative correct objectives (mean per workflow run)", "Cumulative tokens per correct objective (thousands)")
    for a, t in zip(ax.flatten(), titles):
        a.set_title(t)
        a.set_xlabel("objective position within workflow")
        a.grid(alpha=0.3)
    ax[0][0].legend()
    fig.tight_layout()
    p = out / "t2_position.png"
    fig.savefig(p, dpi=130)
    plt.close(fig)
    made.append(p.name)
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", nargs="+", required=True)
    ap.add_argument("--track", choices=["independent", "continual"], required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out) if Path(a.out).is_absolute() else HERE / a.out
    out.mkdir(parents=True, exist_ok=True)
    rows = load(a.stages, a.track)
    if a.track == "continual":
        # the per-workflow drain runs are part of the workflow's cost: attach them to a synthetic row per workflow-run
        pass
    summary = {"stages": a.stages, "track": a.track, "rows": len(rows), "arms": {}}
    task_rows = [r for r in rows if r.get("task") and r.get("kind") != "final-state"]
    for arm in ARMS:
        summary["arms"][arm] = summarize_arm([r for r in task_rows if r["arm"] == arm])
    if a.track == "independent":
        summary["by_category"] = {c: {arm: summarize_arm([r for r in task_rows if r["arm"] == arm and r.get("category") == c]) for arm in ARMS} for c in CATS}
        summary["paired"] = paired_stats(paired(task_rows))
        per_task = defaultdict(lambda: defaultdict(list))
        for r in task_rows:
            per_task[r["task"]][r["arm"]].append(r)
        pt = []
        for t, d in sorted(per_task.items()):
            row = {"task": t}
            for arm in ARMS:
                rr = d.get(arm, [])
                el = [x for x in rr if eligible(x)]
                row[f"{arm}_runs"] = len(rr)
                row[f"{arm}_success"] = sum(is_success(x) for x in el)
                row[f"{arm}_mean_tokens"] = round(sum(tok(x) for x in rr) / len(rr)) if rr else ""
            pt.append(row)
        write_csv(out / "per_task_consistency.csv", pt, ["task", "A_runs", "A_success", "A_mean_tokens", "B_runs", "B_success", "B_mean_tokens"])
        summary["charts"] = charts_t1(task_rows, out)
    else:
        obj = [r for r in task_rows if r.get("kind") != "drain"]
        drain = [r for r in task_rows if r.get("kind") == "drain"]
        summary["drain_tokens"] = {arm: sum(tok(r) for r in drain if r["arm"] == arm) for arm in ARMS}
        summary["drain_memory_learning_tokens"] = {arm: sum(tok(r, "memory") + tok(r, "learning") for r in drain if r["arm"] == arm) for arm in ARMS}
        # workflow totals INCLUDE drain runs (background work after the last objective must be counted)
        summary["arms_with_drain"] = {arm: summarize_arm([r for r in task_rows if r["arm"] == arm]) for arm in ARMS}
        summary["arms"] = {arm: summarize_arm([r for r in obj if r["arm"] == arm]) for arm in ARMS}
        byp = {}
        for arm in ARMS:
            byp[arm] = {}
            for p in range(1, 7):
                rr = [r for r in obj if r["arm"] == arm and r["position"] == p and eligible(r)]
                byp[arm][p] = {"n": len(rr), "success": sum(is_success(r) for r in rr), "mean_tokens": (sum(tok(r) for r in rr) / len(rr)) if rr else None,
                               "first_attempt": sum(bool(r.get("first_attempt_success")) for r in rr)}
        summary["by_position"] = byp
        summary["by_kind"] = {k: {arm: summarize_arm([r for r in obj if r["arm"] == arm and r.get("kind") == k]) for arm in ARMS} for k in ("task", "unrelated")}
        summary["by_workflow"] = {w: {arm: summarize_arm([r for r in obj if r["arm"] == arm and r.get("workflow") == w]) for arm in ARMS} for w in sorted({r.get("workflow") for r in obj})}
        prs = []
        for r in obj:
            prs.append(r)
        pairs = []
        by = defaultdict(dict)
        for r in obj:
            by[(r["task"], r["rep"])][r["arm"]] = r
        pairs = [{"task": k[0], "rep": k[1], "A": v["A"], "B": v["B"]} for k, v in by.items() if "A" in v and "B" in v and eligible(v["A"]) and eligible(v["B"])]
        summary["paired"] = paired_stats(pairs)
        # learning diagnostics for B
        learn = []
        for r in rows:
            if r.get("kind") == "final-state" and r.get("arm") == "B":
                learn.append({"workflow": r["workflow"], "rep": r["rep"], "tables": r.get("profile_stats", {}).get("tables", {})})
        summary["learning_state_B"] = learn
        summary["procedures_injected_calls_B"] = sum((r.get("usage") or {}).get("procedures_injected_calls", 0) for r in obj if r["arm"] == "B")
        summary["charts"] = charts_t2(obj, out)
    write_csv(out / "per_run.csv", per_run_rows(task_rows), PER_RUN_COLS)
    write_csv(out / "aggregate.csv", [{"arm": arm, **{k: v for k, v in summary["arms"][arm].items() if not isinstance(v, dict)}} for arm in ARMS],
              ["arm"] + [k for k in summary["arms"]["A"] if not isinstance(summary["arms"]["A"][k], dict)])
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: summary["arms"][k] for k in ARMS}, indent=1, default=str)[:3000])
    print("paired:", json.dumps(summary.get("paired"), default=str))


if __name__ == "__main__":
    main()
