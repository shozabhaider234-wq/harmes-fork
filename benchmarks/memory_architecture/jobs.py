"""Job definitions for the A2 (test-time learning) and arena (MemoryArena-inspired workflows) suites."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from benchmarks.complete_architecture import common as C
from benchmarks.complete_architecture import runner as CR
from benchmarks.memory_architecture import suite_a2, suite_c


def make_jobs(suite, arms, reps, filt):
    jobs = []
    objs = suite_a2.A2_TASKS if suite == "a2" else suite_c.WORKFLOWS
    objs = [o for o in objs if not filt or o.id in filt]
    for rep in reps:
        for i, o in enumerate(objs):
            for arm in (arms if (i + rep) % 2 == 0 else list(reversed(arms))):
                jobs.append((suite, arm, o, rep))
    return jobs


def discard_partial_workflow(rows_path: Path, arm, wf_id, rep):
    if not rows_path.exists():
        return
    keep, drop = [], []
    for line in rows_path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        (drop if (r.get("arm"), r.get("workflow"), r.get("rep")) == (arm, wf_id, rep) else keep).append(line)
    if drop:
        with open(rows_path.parent / "rows-discarded.jsonl", "a", encoding="utf-8") as fh:
            fh.write("\n".join(drop) + "\n")
        rows_path.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")


def run_job(kind, arm, obj, rep, stage_dir, rows_path, R):
    if kind == "arena":
        done = CR.done_cells(rows_path, ("arm", "workflow", "rep", "kind"))
        if (arm, obj.id, rep, "final-state") in done:
            return
        if R.STOP.is_set():
            raise R.StopRun()
        discard_partial_workflow(rows_path, arm, obj.id, rep)
        CR.run_workflow(arm, obj, rep, stage_dir, rows_path, set())
        return
    run_a2(arm, obj, rep, stage_dir, rows_path, R)


def run_a2(arm, t, rep, stage_dir, rows_path, R):
    if (arm, t.id, rep, "a2-eval") in CR.done_cells(rows_path, ("arm", "task", "rep", "phase")):
        return
    run_id = f"{arm}-{t.id}-r{rep}"
    run_dir = R.RUNROOT / stage_dir.name / run_id
    shutil.rmtree(run_dir, ignore_errors=True)
    home, ws_exp, ws_eval = run_dir / "home", run_dir / "ws_experience", run_dir / "ws_eval"
    ws_exp.mkdir(parents=True)
    ws_eval.mkdir()
    usage_log = run_dir / "usage.jsonl"
    C.make_home(arm, home)
    svc = t.service() if t.service else None
    port = svc.port if svc else None
    t_start = time.time()
    try:
        t.exp_setup(ws_exp, svc)
        res, inv, tot, att, bad = R.invoke(arm, home, ws_exp, t.exp_prompt(port), t.budget_s, usage_log)
        ok1, d1 = t.exp_check(ws_exp, svc)
        corr_given, ok2 = False, ok1
        corr = t.correction(d1) if not ok1 else ""
        if corr and res["session"] and not res["timed_out"] and not bad:
            corr_given = True
            r2, inv2, tot2, att2, bad2 = R.invoke(arm, home, ws_exp, corr, t.budget_s // 2, usage_log, resume=res["session"])
            inv += inv2
            tot = CR.merge_usage(tot, tot2)
            ok2, d2 = t.exp_check(ws_exp, svc)
        r_exp = CR.result_fields(arm, None, run_dir, home, [res["session"]], inv, tot, time.time() - t_start, ok2, d1, {})
        exp_row = {k: r_exp[k] for k in ("usage", "tool_calls", "api_calls_db", "db_aux_rows", "tool_names", "ram_peak_total_mb", "wall_s", "model_ok")}
        exp_row.update({"arm": arm, "arm_name": CR.ARMNAME[arm], "task": t.id, "theme": t.theme, "rep": rep, "phase": "a2-experience", "status": "ok" if not bad else "infra_failure",
                        "experience_ok_first": bool(ok1), "correction_given": corr_given, "experience_ok_final": bool(ok2), "exp_detail": d1[:200], "finished_at": CR.now()})
        if bad:
            raise RuntimeError("experience session failed for infrastructure reasons")
        if hasattr(svc, "_mark"):
            svc._mark = svc.oversize
        t.eval_setup(ws_eval, svc)
        t1 = time.time()
        res, inv, tot, att, bad = R.invoke(arm, home, ws_eval, t.eval_prompt(port), t.budget_s, usage_log)
        ok, detail = t.eval_score(ws_eval, svc)
        if res["timed_out"]:
            ok = False
        status = "success" if ok else ("timeout" if res["timed_out"] else ("infra_failure" if bad else "failure"))
        r = CR.result_fields(arm, None, run_dir, home, [res["session"]], inv, tot, time.time() - t1, ok, detail, {})
        row = dict(r)
        row.update({"arm": arm, "arm_name": CR.ARMNAME[arm], "task": t.id, "theme": t.theme, "rep": rep, "phase": "a2-eval", "comp": "A2", "suite": "A", "status": status, "retries": att,
                    "difficulty": t.difficulty, "profile_stats": CR.snapshot_stats(home, arm), "native_memory": CR.native_memory_files(home), "feature_audit": C.feature_audit(arm, home, tot),
                    "memory_tool_calls": sum(r["tool_names"].get(x, 0) for x in R.MEM_TOOLS), "history_tool_calls": sum(r["tool_names"].get(x, 0) for x in R.HIST_TOOLS), "output_tail": res["output_tail"][-400:]})
        R.export_trace(home, [res["session"]], stage_dir / "traces" / f"{run_id}-eval.json")
        if status != "infra_failure":
            CR.append_row(rows_path, exp_row)
            CR.append_row(rows_path, row)
            src = home / "learning"
            if src.exists():
                shutil.copytree(src, stage_dir / "learning_state" / run_id, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock"))
        print(f"[{CR.now()}] {run_id}: exp_first={ok1} corr={corr_given} -> eval {status} tokens={tot['buckets']['total']['total_tokens']} ({detail[:80]})", flush=True)
    finally:
        if svc:
            svc.stop()
        R.finish(run_id, run_dir, home, stage_dir)
        C.stop_memd(home)
        C.purge_credentials(home)
        shutil.rmtree(run_dir, ignore_errors=True)
