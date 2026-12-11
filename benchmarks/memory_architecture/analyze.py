"""Analysis of the memory-architecture benchmark. Reads results/<stage>/rows.jsonl for every stage directory given (default: all `rep*`),
writes summary.json, CSVs and charts to results/analysis/. numpy + matplotlib only.

Units
  static : phase == "eval"            (one scored objective; ingestion of its history is a separate cost shared by the history's questions)
  a2     : phase == "a2-eval"         (experience session = separate cost)
  arena  : kind in {task, followup, unrelated}  (final success after at most one standardized feedback; first-attempt success also kept)
Token cost of an objective = its own evaluation tokens + its amortized share of ingestion (static: history ingestion / questions of that history,
a2: experience tokens, arena: everything already inside the objective rows; drain/background rows are attributed to the workflow).
"""
from __future__ import annotations

import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
ARMS = ("A", "B")
rng = np.random.default_rng(20260611)


def load(stages):
    rows = []
    for st in stages:
        p = RES / st / "rows.jsonl"
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                r["_stage"] = st
                rows.append(r)
    return rows


def T(r, bucket="total", f="total_tokens"):
    return ((r.get("usage") or {}).get("buckets") or {}).get(bucket, {}).get(f, 0) or 0


def usage_vec(r):
    b = (r.get("usage") or {}).get("buckets", {}).get("total", {})
    return {"total": b.get("total_tokens", 0) or 0, "cached": b.get("cached_tokens", 0) or 0, "uncached": b.get("uncached_input_tokens", 0) or 0, "output": b.get("output_tokens", 0) or 0,
            "input": b.get("input_tokens", 0) or 0, "calls": b.get("calls", 0) or 0,
            "main": T(r, "main"), "memory": T(r, "memory"), "learning": T(r, "learning"), "other": T(r, "other")}


def add(a, b):
    return {k: a.get(k, 0) + b.get(k, 0) for k in set(a) | set(b)}


def ok_row(r):
    return r.get("status") not in ("infra_failure", "runner_error", None)


def build_units(rows):
    """-> list of dicts (one per scored objective) with arm, suite, comp, cluster, rep, success, tokens (own+amortized), etc.; plus ingestion/experience cost records."""
    units, ingest = [], {}
    ing_final = {(r["arm"], r["history"], r["rep"]): r for r in rows if r.get("phase") == "ingest-final"}
    nq = defaultdict(int)
    for r in rows:
        if r.get("phase") == "eval":
            nq[(r["arm"], r["history"], r["rep"])] += 1
    exp = {(r["arm"], r["task"], r["rep"]): r for r in rows if r.get("phase") == "a2-experience"}
    for r in rows:
        ph = r.get("phase")
        if ph == "eval" and ok_row(r):
            key = (r["arm"], r["history"], r["rep"])
            ing = ing_final.get(key)
            share = usage_vec(ing) if ing else {}
            n = max(1, nq[key])
            amort = {k: v / n for k, v in share.items()}
            own = usage_vec(r)
            u = {"kind": "static", "arm": r["arm"], "suite": r["suite"], "comp": r["comp"], "cluster": r["history"], "rep": r["rep"], "id": r["qid"], "scale": r["scale"], "success": bool(r["success"]),
                 "first": bool(r["success"]), "own": own, "amort_ing": amort, "ing_full": share, "evidence": r.get("evidence"), "answer_state": r.get("answer_state"), "abstain_type": r.get("abstain_type"),
                 "difficulty": r.get("difficulty"), "evidence_pos": r.get("evidence_pos") or [], "ram": r.get("ram_peak_total_mb"), "mem_calls": r.get("memory_tool_calls", 0), "hist_calls": r.get("history_tool_calls", 0),
                 "status": r.get("status"), "wall_s": r.get("wall_s"), "feature_audit": r.get("feature_audit"), "detail": r.get("detail"), "output_tail": r.get("output_tail")}
            units.append(u)
        elif ph == "a2-eval" and ok_row(r):
            e = exp.get((r["arm"], r["task"], r["rep"]))
            units.append({"kind": "a2", "arm": r["arm"], "suite": "A", "comp": "A2", "cluster": r["task"], "rep": r["rep"], "id": r["task"], "scale": "n/a", "success": bool(r["success"]), "first": bool(r["success"]),
                          "own": usage_vec(r), "amort_ing": usage_vec(e) if e else {}, "ing_full": usage_vec(e) if e else {}, "status": r.get("status"), "ram": r.get("ram_peak_total_mb"),
                          "mem_calls": r.get("memory_tool_calls", 0), "hist_calls": r.get("history_tool_calls", 0), "detail": r.get("detail"), "procedures_injected_calls": (r.get("usage") or {}).get("procedures_injected_calls", 0),
                          "exp_ok_first": (e or {}).get("experience_ok_first"), "wall_s": r.get("wall_s")})
        elif r.get("track") == "continual" and r.get("kind") in ("task", "followup", "unrelated") and r.get("workflow", "").startswith("MA-") and ok_row(r):
            units.append({"kind": "arena", "arm": r["arm"], "suite": "C", "comp": "AG", "cluster": r["workflow"], "rep": r["rep"], "id": r["task"], "scale": "n/a", "success": bool(r["success"]),
                          "first": bool(r.get("first_attempt_success")), "own": usage_vec(r), "amort_ing": {}, "ing_full": {}, "position": r.get("position"), "okind": r["kind"], "status": r.get("status"),
                          "ram": r.get("ram_peak_total_mb"), "mem_calls": sum((r.get("tool_names") or {}).get(x, 0) for x in ("memory", "memd_memory")), "hist_calls": (r.get("tool_names") or {}).get("session_search", 0),
                          "procedures_injected_calls": (r.get("usage") or {}).get("procedures_injected_calls", 0), "wall_s": r.get("wall_s"), "detail": r.get("detail")})
    drains = [r for r in rows if r.get("track") == "continual" and r.get("kind") == "drain" and str(r.get("workflow", "")).startswith("MA-")]
    return units, ing_final, exp, drains


def cost(u, with_ing=True):
    v = dict(u["own"])
    if with_ing:
        v = add(v, u["amort_ing"])
    return v


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n * 2
    return min(1.0, p)


def pair(units, filt=lambda u: True):
    by = defaultdict(dict)
    for u in units:
        if filt(u):
            by[(u["id"], u["rep"])][u["arm"]] = u
    return [(v["A"], v["B"]) for v in by.values() if "A" in v and "B" in v]


def cluster_boot(pairs, stat, n=2000):
    """pairs grouped by cluster; resample clusters with replacement."""
    cl = defaultdict(list)
    for a, b in pairs:
        cl[a["cluster"]].append((a, b))
    keys = list(cl)
    if not keys:
        return None
    out = []
    for _ in range(n):
        pick = rng.integers(0, len(keys), len(keys))
        sample = [p for i in pick for p in cl[keys[i]]]
        out.append(stat(sample))
    return [round(float(np.percentile(out, 2.5)), 4), round(float(np.percentile(out, 97.5)), 4)]


def rate(units, arm, filt=lambda u: True):
    us = [u for u in units if u["arm"] == arm and filt(u)]
    return sum(u["success"] for u in us), len(us)


def totals(units, arm, filt=lambda u: True, with_ing=True, ing_once=True):
    """Sum token vectors. Ingestion shares are amortized per question so the sum equals the true ingestion cost once per history/rep."""
    out = {}
    for u in units:
        if u["arm"] == arm and filt(u):
            out = add(out, cost(u, with_ing))
    return out


def summarize(units, filt, label):
    r = {"label": label}
    for arm in ARMS:
        s, n = rate(units, arm, filt)
        first = sum(u["first"] for u in units if u["arm"] == arm and filt(u))
        tt = totals(units, arm, filt)
        ev = totals(units, arm, filt, with_ing=False)
        r[arm] = {"n": n, "success": s, "accuracy": round(s / n, 4) if n else None, "first_attempt": first, "tokens_total": round(tt.get("total", 0)), "tokens_eval": round(ev.get("total", 0)),
                  "tokens_ingest": round(tt.get("total", 0) - ev.get("total", 0)), "cached": round(tt.get("cached", 0)), "uncached": round(tt.get("uncached", 0)), "output": round(tt.get("output", 0)),
                  "memory_tokens": round(tt.get("memory", 0)), "learning_tokens": round(tt.get("learning", 0)), "main_tokens": round(tt.get("main", 0)), "other_tokens": round(tt.get("other", 0)),
                  "tokens_per_success": round(tt.get("total", 0) / s) if s else None, "successes_per_million": round(s * 1e6 / tt["total"], 3) if tt.get("total") else None,
                  "mem_tool_calls": sum(u.get("mem_calls", 0) for u in units if u["arm"] == arm and filt(u)), "hist_tool_calls": sum(u.get("hist_calls", 0) for u in units if u["arm"] == arm and filt(u)),
                  "median_ram_mb": round(float(np.median([u["ram"] for u in units if u["arm"] == arm and filt(u) and u.get("ram")] or [0])), 1)}
    pr = pair(units, filt)
    b = sum(1 for a, c in pr if a["success"] and not c["success"])   # A only
    c_ = sum(1 for a, c in pr if c["success"] and not a["success"])  # B only
    r["paired"] = {"pairs": len(pr), "only_A": b, "only_B": c_, "mcnemar_exact_p": round(mcnemar_exact(b, c_), 4)}
    if pr:
        r["paired"]["success_diff_B_minus_A"] = round(float(np.mean([int(c["success"]) - int(a["success"]) for a, c in pr])), 4)
        r["paired"]["success_diff_ci95_cluster"] = cluster_boot(pr, lambda s: float(np.mean([int(c["success"]) - int(a["success"]) for a, c in s])))
        ta = lambda s: sum(cost(a)["total"] for a, _ in s)
        tb = lambda s: sum(cost(c)["total"] for _, c in s)
        r["paired"]["token_ratio_B_over_A"] = round(tb(pr) / ta(pr), 4) if ta(pr) else None
        r["paired"]["token_ratio_ci95_cluster"] = cluster_boot(pr, lambda s: tb(s) / ta(s) if ta(s) else float("nan"))
        r["paired"]["clusters"] = len({a["cluster"] for a, _ in pr})
    return r


def per_group(units, keyf, labels):
    return {lab: summarize(units, lambda u, lab=lab: keyf(u) == lab, str(lab)) for lab in labels}


def evidence_dist(u):
    pos = u.get("evidence_pos") or []
    if not pos:
        return "n/a"
    e = min(pos)
    return "early" if e < 1 / 3 else ("mid" if e < 2 / 3 else "late")


def diagnostics(units):
    out = {}
    for arm in ARMS:
        st = [u for u in units if u["arm"] == arm and u["kind"] == "static" and u.get("evidence") and u["evidence"].get("n_gold")]
        def mean(xs):
            xs = [x for x in xs if x is not None]
            return round(float(np.mean(xs)), 4) if xs else None
        d = {"n": len(st), "gold_recall_mean": mean([u["evidence"]["gold_recall"] for u in st]), "gold_complete_rate": mean([1.0 if u["evidence"]["gold_complete"] else 0.0 for u in st]),
             "gold_via_tool_recall_mean": mean([u["evidence"]["gold_via_tool_recall"] for u in st]),
             "gold_in_system_prompt_rate": mean([1.0 if u["evidence"]["gold_instr"] else 0.0 for u in st]),
             "distractor_reach_mean": mean([u["evidence"]["distract_reach"] for u in st]),
             "success_given_complete": mean([1.0 if u["success"] else 0.0 for u in st if u["evidence"]["gold_complete"]]),
             "success_given_incomplete": mean([1.0 if u["success"] else 0.0 for u in st if not u["evidence"]["gold_complete"]])}
        out[arm] = d
    return out


def failure_taxonomy(units, persistence):
    """Classify every failed static objective with the evidence the harness recorded (see the report for the exact rule order)."""
    rows = []
    for u in units:
        if u["kind"] != "static" or u["success"]:
            continue
        ev = u.get("evidence") or {}
        n_gold = ev.get("n_gold", 0)
        pers = persistence.get((u["arm"], u["cluster"], u["rep"]), {}).get(u["id"], {})
        in_mem = len(pers.get("in_memory", [])) if pers else None
        in_sess = len(pers.get("in_sessions", [])) if pers else None
        state = u.get("answer_state")
        retr = (u.get("mem_calls", 0) + u.get("hist_calls", 0)) > 0
        if u.get("status") == "timeout" or (u.get("detail") or "").endswith("missing"):
            cat = "agent execution failed (timeout / no answer)"
        elif u.get("abstain_type") == "answerable-uncertain" and state == "abstained":
            cat = "over-abstention on an answerable question"
        elif n_gold == 0:
            cat = "unanswerable: fabricated answer (hallucination)" if u.get("abstain_type") == "unanswerable" else "no gold evidence recorded"
        elif ev.get("gold_complete"):
            cat = "reasoning/answering failed despite complete evidence in context"
        elif not retr and not ev.get("gold_any"):
            cat = "no retrieval attempted; evidence never in context"
        elif ev.get("gold_any") and not ev.get("gold_complete"):
            cat = "insufficient evidence collected (partial recall)"
        elif retr:
            cat = "retrieval attempted but gold evidence not found"
        else:
            cat = "other"
        rows.append({"arm": u["arm"], "id": u["id"], "rep": u["rep"], "comp": u["comp"], "scale": u["scale"], "category": cat, "gold_recall": ev.get("gold_recall"), "persisted_in_memory": in_mem,
                     "persisted_in_sessions": in_sess, "n_gold": n_gold, "mem_calls": u.get("mem_calls"), "hist_calls": u.get("hist_calls"), "answer_state": state})
    return rows


def abstention(units):
    out = {}
    for arm in ARMS:
        b5 = [u for u in units if u["arm"] == arm and u["comp"] == "B5"]
        un = [u for u in b5 if u["abstain_type"] == "unanswerable"]
        an = [u for u in b5 if u["abstain_type"] == "answerable-uncertain"]
        out[arm] = {"unanswerable_n": len(un), "correct_abstention": sum(u["success"] for u in un), "hallucinated": sum(u["answer_state"] == "wrong" for u in un),
                    "answerable_n": len(an), "answerable_correct": sum(u["success"] for u in an), "incorrect_abstention": sum(u["answer_state"] == "abstained" for u in an)}
        allst = [u for u in units if u["arm"] == arm and u["kind"] == "static" and u["comp"] != "B5"]
        out[arm]["abstained_on_other_answerable_questions"] = sum(u["answer_state"] == "abstained" for u in allst)
        out[arm]["other_answerable_n"] = len(allst)
    return out


def workflow_completion(units):
    out = {}
    for arm in ARMS:
        w = defaultdict(list)
        for u in units:
            if u["kind"] == "arena" and u["arm"] == arm:
                w[(u["cluster"], u["rep"])].append(u)
        full = sum(1 for v in w.values() if len(v) == 6 and all(x["success"] for x in v))
        firstfull = sum(1 for v in w.values() if len(v) == 6 and all(x["first"] for x in v))
        out[arm] = {"workflows": len(w), "completed_all_6": full, "completed_first_attempt_all_6": firstfull}
    return out


def write_csv(path, rows):
    if not rows:
        return
    keys = sorted({k for r in rows for k in r})
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def flat(u):
    d = {k: v for k, v in u.items() if k not in ("own", "amort_ing", "ing_full", "evidence", "feature_audit", "output_tail", "evidence_pos")}
    for k, v in cost(u, False).items():
        d[f"eval_{k}"] = v
    for k, v in u["amort_ing"].items():
        d[f"amort_ingest_{k}"] = round(v, 1)
    ev = u.get("evidence") or {}
    d["gold_recall"], d["gold_complete"], d["distract_reach"] = ev.get("gold_recall"), ev.get("gold_complete"), ev.get("distract_reach")
    d["evidence_distance"] = evidence_dist(u)
    return d


def resource_tables(rows, ing_final):
    out = []
    for (arm, h, rep), r in sorted(ing_final.items()):
        ps = r.get("profile_stats") or {}
        out.append({"arm": arm, "history": h, "scale": r.get("scale"), "rep": rep, "sessions": r.get("n_sessions"), "history_tokens_est": r.get("history_tokens_est"), "ingest_tokens": T(r),
                    "peak_ram_total_mb": r.get("ram_peak_total_mb"), "peak_ram_agent_mb": r.get("ram_peak_agent_mb"), "peak_ram_daemon_mb": r.get("ram_peak_daemon_mb"), "profile_mb": round((ps.get("profile_bytes") or 0) / 2 ** 20, 2),
                    "state_db_mb": round((ps.get("state_db_bytes") or 0) / 2 ** 20, 3), "memd_dir_mb": round((ps.get("memd_db_bytes") or 0) / 2 ** 20, 2), "learning_dir_kb": round((ps.get("learning_bytes") or 0) / 1024, 1),
                    "memory_md_bytes": (r.get("native_memory") or {}).get("MEMORY.md"), "user_md_bytes": (r.get("native_memory") or {}).get("USER.md"),
                    "snapshot_tokens": (r.get("feature_audit") or {}).get("snapshot_tokens"), "wall_s": r.get("wall_s")})
    return out


def charts(units, outdir):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return
    comps = ["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4", "B5", "AG"]
    fig, ax = plt.subplots(figsize=(9, 4))
    w = 0.38
    for j, arm in enumerate(ARMS):
        vals = []
        for c in comps:
            s, n = rate(units, arm, lambda u, c=c: u["comp"] == c)
            vals.append(100 * s / n if n else 0)
        ax.bar([i + (j - 0.5) * w for i in range(len(comps))], vals, w, label={"A": "Original Hermes", "B": "Our architecture"}[arm], color=["#4c78a8", "#e45756"][j])
    ax.set_xticks(range(len(comps)))
    ax.set_xticklabels(comps)
    ax.set_ylabel("success %")
    ax.legend()
    ax.set_title("Success by memory competency")
    fig.tight_layout()
    fig.savefig(outdir / "competency.png", dpi=130)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(6, 4))
    for j, arm in enumerate(ARMS):
        vals = []
        for sc in ("small", "medium", "large"):
            s, n = rate(units, arm, lambda u, sc=sc: u.get("scale") == sc)
            vals.append(100 * s / n if n else 0)
        ax.plot(["small (8k)", "medium (24k)", "large (48k)"], vals, marker="o", label={"A": "Original Hermes", "B": "Our architecture"}[arm], color=["#4c78a8", "#e45756"][j])
    ax.set_ylabel("success %")
    ax.set_ylim(0, 100)
    ax.legend()
    ax.set_title("Static-suite success vs history size")
    fig.tight_layout()
    fig.savefig(outdir / "scale.png", dpi=130)
    plt.close(fig)


def main():
    stages = sys.argv[1:] or sorted(d.name for d in RES.iterdir() if d.is_dir() and d.name.startswith("rep"))
    rows = load(stages)
    units, ing_final, exp, drains = build_units(rows)
    outdir = RES / "analysis"
    outdir.mkdir(exist_ok=True)
    persistence = {k: v.get("persistence", {}).get("questions", {}) for k, v in ing_final.items()}
    S = {"stages": stages, "n_rows": len(rows), "n_units": len(units)}
    S["overall"] = summarize(units, lambda u: True, "overall")
    S["suites"] = {"A (MemoryAgentBench-inspired)": summarize(units, lambda u: u["suite"] == "A", "A"), "B (LongMemEval-inspired)": summarize(units, lambda u: u["suite"] == "B", "B"),
                   "C (MemoryArena-inspired)": summarize(units, lambda u: u["suite"] == "C", "C"), "conversational (A1,A3,A4,B1-B5)": summarize(units, lambda u: u["kind"] == "static", "static"),
                   "agentic (A2 + C)": summarize(units, lambda u: u["kind"] in ("a2", "arena"), "agentic")}
    S["competencies"] = per_group(units, lambda u: u["comp"], ["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4", "B5", "AG"])
    S["scale"] = per_group(units, lambda u: u.get("scale"), ["small", "medium", "large"])
    S["evidence_distance"] = per_group([u for u in units if u["kind"] == "static"], evidence_dist, ["early", "mid", "late", "n/a"])
    S["rep"] = per_group(units, lambda u: u["rep"], sorted({u["rep"] for u in units}))
    S["difficulty"] = per_group([u for u in units if u["kind"] == "static"], lambda u: u.get("difficulty"), ["medium", "hard"])
    S["diagnostics_retrieval"] = diagnostics(units)
    S["abstention"] = abstention(units)
    S["workflow_completion"] = workflow_completion(units)
    # arena first-attempt vs final, unrelated objectives
    S["arena_unrelated"] = {arm: rate(units, arm, lambda u: u["kind"] == "arena" and u.get("okind") == "unrelated") for arm in ARMS}
    S["arena_position"] = per_group([u for u in units if u["kind"] == "arena"], lambda u: u.get("position"), [1, 2, 3, 4, 5, 6])
    # cost split (all units + background rows of the arena workflows)
    split = {}
    for arm in ARMS:
        ing_static = sum(usage_vec(r)["total"] for (a, h, rep), r in ing_final.items() if a == arm)
        exp_t = sum(usage_vec(r)["total"] for (a, t, rep), r in exp.items() if a == arm)
        ev_static = sum(cost(u, False)["total"] for u in units if u["arm"] == arm and u["kind"] == "static")
        ev_a2 = sum(cost(u, False)["total"] for u in units if u["arm"] == arm and u["kind"] == "a2")
        ev_arena = sum(cost(u, False)["total"] for u in units if u["arm"] == arm and u["kind"] == "arena")
        dr = sum(usage_vec(r)["total"] for r in drains if r["arm"] == arm)
        split[arm] = {"static_ingestion": ing_static, "a2_experience": exp_t, "static_evaluation": ev_static, "a2_evaluation": ev_a2, "arena_objectives": ev_arena, "arena_drain": dr,
                      "grand_total": ing_static + exp_t + ev_static + ev_a2 + ev_arena + dr}
    S["cost_split"] = split
    ptab = failure_taxonomy(units, persistence)
    S["failure_taxonomy"] = {arm: dict(sorted(defaultdict(int, {c: sum(1 for p in ptab if p["arm"] == arm and p["category"] == c) for c in {p["category"] for p in ptab}}).items())) for arm in ARMS}
    # long-range (A3) focus
    S["long_range_A3"] = {"summary": summarize(units, lambda u: u["comp"] == "A3", "A3"),
                          "per_question": [{k: u[k] for k in ("arm", "id", "rep", "success", "answer_state")} | {"gold_recall": (u.get("evidence") or {}).get("gold_recall"), "mem_calls": u.get("mem_calls"), "hist_calls": u.get("hist_calls")} for u in units if u["comp"] == "A3"]}
    S["persistence"] = {arm: {"gold_tokens": sum(len(q.get("in_memory", [])) + 0 for (a, h, rep), qs in persistence.items() if a == arm for q in qs.values()),
                              "in_memory": sum(len(q.get("in_memory", [])) for (a, h, rep), qs in persistence.items() if a == arm for q in qs.values()),
                              "in_sessions": sum(len(q.get("in_sessions", [])) for (a, h, rep), qs in persistence.items() if a == arm for q in qs.values()),
                              "total_gold": sum(q.get("n_gold", 0) for (a, h, rep), qs in persistence.items() if a == arm for q in qs.values())} for arm in ARMS}
    for arm in ARMS:
        S["persistence"][arm].pop("gold_tokens", None)
    # B feature audit: every B profile had the daemon and snapshot
    audits = [u.get("feature_audit") for u in units if u["arm"] == "B" and u.get("feature_audit")]
    S["feature_audit_B"] = {"audited": len(audits), "with_compact_snapshot": sum(1 for a in audits if a.get("compact_snapshots")), "single_tool_surface": sum(1 for a in audits if a.get("single_tool_surface")),
                            "degraded_events": sum(a.get("degraded_events", 0) for a in audits), "prefetch_injected_calls": sum(a.get("prefetch_injected_calls", 0) for a in audits),
                            "procedures_injected_calls": sum(a.get("procedures_injected_calls", 0) for a in audits)}
    S["reviews_B"] = {}
    for arm in ARMS:
        rc = defaultdict(int)
        for r in rows:
            if r.get("arm") == arm and r.get("usage"):
                for k, v in (r["usage"].get("review_calls") or {}).items():
                    rc[k] += v
        S["reviews_B" if arm == "B" else "reviews_A"] = dict(rc)
    S["excluded"] = {"infra_failure_or_runner_error_rows": sum(1 for r in rows if r.get("status") in ("infra_failure", "runner_error")),
                     "timeouts": {arm: sum(1 for u in units if u["arm"] == arm and u.get("status") == "timeout") for arm in ARMS}}
    (outdir / "summary.json").write_text(json.dumps(S, indent=1, default=str), encoding="utf-8")
    write_csv(outdir / "per_objective.csv", [flat(u) for u in units])
    write_csv(outdir / "failure_taxonomy.csv", ptab)
    write_csv(outdir / "resource_by_history.csv", resource_tables(rows, ing_final))
    agg = []
    for blk in ("suites", "competencies", "scale", "evidence_distance", "rep", "difficulty"):
        for k, v in S[blk].items():
            for arm in ARMS:
                agg.append({"block": blk, "group": k, "arm": arm, **v[arm], **{f"paired_{a}": b for a, b in v["paired"].items()}})
    write_csv(outdir / "aggregate.csv", agg)
    charts(units, outdir)
    print(json.dumps({"units": len(units), "overall": S["overall"][ "A"] | {"arm": "A"}, "overallB": S["overall"]["B"], "paired": S["overall"]["paired"]}, indent=1, default=str)[:2500])


if __name__ == "__main__":
    main()
