"""Memory-architecture benchmark runner (real `hermes chat -q` processes for both arms; reuses the validated complete_architecture harness).

  python runner.py static --stage S --reps 1 [--arms A B] [--histories H1 ..] [--concurrency 2]
  python runner.py a2     --stage S --reps 1 ...
  python runner.py arena  --stage S --reps 1 ...

Static suites (A1/A3/A4/B1-B5): per (arm, history, rep) the history is ingested session by session in ONE persistent profile (each session is a new
`hermes chat -q` process), the post-ingestion profile is kept on disk, and each question is asked on its own isolated COPY of it in a fresh workspace.
Ingestion is counted once per history; the evaluation tokens of each question are recorded separately.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import traceback
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.complete_architecture import common as C  # noqa: E402
from benchmarks.complete_architecture import runner as CR  # noqa: E402
from benchmarks.memory_architecture import world, world_decoupled, world_final, scoring  # noqa: E402

C.TAP = HERE / "tap"
RUNROOT = Path(os.environ.get("MA_RUNROOT", str(Path(os.environ.get("TEMP", "C:/Temp")) / "ma_runs")))
CR.RUNROOT = RUNROOT
ARMNAME = CR.ARMNAME
_tls = threading.local()
STOP = threading.Event()
_infra_streak = {"n": 0}
_streak_lock = threading.Lock()
_orig_clean_env = C.clean_env


def _clean_env(home, usage_log):
    env = _orig_clean_env(home, usage_log)
    ev = getattr(_tls, "evidence", None)
    if ev:
        env["CX_EVIDENCE"] = str(ev)
    return env


C.clean_env = _clean_env
LEAK_MARKERS = ("complete_architecture", "hermes-baseline", "memory_architecture")


_PROFILE_MARKERS = ("/home/", "/base/", "/base\"", "state.db", "/memd/", "/learning", "/memories/", "/sessions/request_dump")


def _touches_profile(blob, home):
    """True when a tool call addresses the agent's own profile files (memory databases, session DB, learning state,
    native memory files) instead of going through the memory tools. The workspace path (…/ws) is legitimate."""
    text = blob.lower().replace("\\\\", "/").replace("\\", "/")
    if Path(home).as_posix().lower() in text:
        return True
    return "/ma_runs/" in text and any(m in text for m in _PROFILE_MARKERS)


def _tool_access_violation(home, session_ids):
    return _tool_names_used(home, session_ids)["private_path_access"]


def _tool_names_used(home, session_ids):
    """Tool names actually executed, unwrapping the lazy `tool_call` meta-tool (its arguments hold {"calls": [{"name": ..}]}), and a flag for any call touching
    this benchmark's private packages (fixtures / ground truth live there, never in the agent workspace)."""
    import sqlite3
    names, leak = {}, False
    try:
        db = sqlite3.connect(f"file:{(Path(home) / 'state.db').as_posix()}?mode=ro", uri=True, timeout=10)
        for sid in session_ids:
            for (tc,) in db.execute("SELECT tool_calls FROM messages WHERE session_id=? AND tool_calls IS NOT NULL", (sid,)):
                try:
                    calls = json.loads(tc)
                except Exception:
                    continue
                for c in calls:
                    fn = (c.get("function") or {}).get("name") or c.get("name")
                    blob = json.dumps(c)
                    leak = leak or any(m in blob for m in LEAK_MARKERS) or _touches_profile(blob, home)
                    inner = []
                    if fn == "tool_call":
                        try:
                            args = json.loads((c.get("function") or {}).get("arguments") or "{}")
                            inner = [x.get("name") for x in (args.get("calls") or []) if isinstance(x, dict)]
                        except Exception:
                            inner = []
                    for n in inner or [fn]:
                        names[n] = names.get(n, 0) + 1
        db.close()
    except Exception:
        pass
    return {"tool_names": names, "private_path_access": leak}


C.tool_names_used = _tool_names_used
MEM_TOOLS, HIST_TOOLS = ("memory", "memd_memory"), ("session_search",)


class StopRun(Exception):
    pass


def note_infra(failed: bool):
    with _streak_lock:
        _infra_streak["n"] = _infra_streak["n"] + 1 if failed else 0
        if _infra_streak["n"] >= 4:
            STOP.set()


class _SuspensionWatch:
    """Detects the host sleeping: a beat every 5 s; a gap over 60 s means the machine was suspended, so a timeout that
    overlaps it is an infrastructure failure to retry, not a task failure."""

    def __init__(self):
        self.gaps = []
        self._last = time.time()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            time.sleep(5)
            now = time.time()
            if now - self._last > 60:
                self.gaps.append((self._last, now))
            self._last = now

    def overlaps(self, start, end):
        return any(a < end and b > start for a, b in self.gaps)


SUSPENSION = _SuspensionWatch()


def fingerprint(home):
    """(size, mtime) of the files a clone must never modify in its base profile."""
    files = [Path(home) / "state.db", *sorted((Path(home) / "memd").glob("*.db")), *sorted((Path(home) / "memories").glob("*.md"))]
    return {f.name: (f.stat().st_size, f.stat().st_mtime_ns) for f in files if f.is_file()}


def check_clone(arm, base, clone, base_print):
    """Fail closed before a question: the clone must carry the base profile's memory identity and the base must be intact."""
    if fingerprint(base) != base_print:
        raise RuntimeError(f"base profile {base} changed since ingestion; isolation violated")
    if arm == "B":
        from memd.clients.python import profile_ids
        a, b = profile_ids.read(base), profile_ids.read(clone)
        if a is None or b is None or a["profile_id"] != b["profile_id"]:
            raise RuntimeError(f"clone {clone} does not carry the memory identity of {base}")


def invoke(arm, home, ws, prompt, budget_s, usage_log, resume=None):
    """invoke with infra-failure retry (<=2) and a global circuit breaker on repeated provider failures."""
    attempts, retry_usage = 0, CR.empty_usage()
    total = CR.empty_usage()
    inv = []
    while True:
        if STOP.is_set():
            raise StopRun()
        started = time.time()
        res = CR.invoke(arm, home, ws, prompt, budget_s, usage_log, resume=resume)
        inv.append(res)
        total = CR.merge_usage(total, res["usage"])
        bad = CR.infra_failure(res, arm, home) or (res.get("timed_out") and SUSPENSION.overlaps(started, time.time()))
        note_infra(bad)
        if bad and attempts < 2 and not STOP.is_set():
            retry_usage = CR.merge_usage(retry_usage, res["usage"])
            attempts += 1
            time.sleep(45 * attempts)
            continue
        return res, inv, total, attempts, bad


def evidence_stats(tap_rows, q) -> dict:
    """What reached the main model, by context source. Indices refer to q.gold / q.distract."""
    main = [r for r in tap_rows if r.get("req_tools")]
    out = {"n_gold": len(q.gold), "n_distract": len(q.distract)}
    for kind in ("gold", "distract"):
        seen = {"instr": set(), "tool": set(), "conv": set()}
        for r in main:
            for src in seen:
                seen[src] |= set(r.get(f"ev_{kind}_{src}") or [])
        out[f"{kind}_instr"], out[f"{kind}_tool"], out[f"{kind}_conv"] = (sorted(seen[s]) for s in ("instr", "tool", "conv"))
        out[f"{kind}_any"] = sorted(seen["instr"] | seen["tool"] | seen["conv"])
    n = max(1, len(q.gold))
    out["gold_recall"] = round(len(out["gold_any"]) / n, 3) if q.gold else None
    out["gold_complete"] = (len(out["gold_any"]) == len(q.gold)) if q.gold else None
    out["gold_via_tool_recall"] = round(len(out["gold_tool"]) / n, 3) if q.gold else None
    out["distract_reach"] = round(len(out["distract_any"]) / max(1, len(q.distract)), 3) if q.distract else None
    return out


def tool_counts(names: dict) -> dict:
    return {"memory_tool_calls": sum(names.get(t, 0) for t in MEM_TOOLS), "history_tool_calls": sum(names.get(t, 0) for t in HIST_TOOLS),
            "other_tool_calls": sum(v for k, v in names.items() if k not in MEM_TOOLS + HIST_TOOLS)}


def export_trace(home: Path, session_ids, out: Path):
    """Compact trace of the evaluated session(s) for failure diagnosis: every assistant tool call (name + arguments) and a head of every tool result."""
    import sqlite3
    trace = []
    try:
        db = sqlite3.connect(f"file:{(Path(home) / 'state.db').as_posix()}?mode=ro", uri=True, timeout=10)
        for sid in session_ids:
            for role, content, tc, tname in db.execute("SELECT role, content, tool_calls, tool_name FROM messages WHERE session_id=? ORDER BY id", (sid,)):
                if role == "assistant" and tc:
                    try:
                        for c in json.loads(tc):
                            f = c.get("function") or {}
                            trace.append({"call": f.get("name"), "args": (f.get("arguments") or "")[:600]})
                    except Exception:
                        pass
                if role == "tool":
                    trace.append({"result": tname, "head": (content or "")[:700], "chars": len(content or "")})
                elif role in ("user", "assistant") and content:
                    trace.append({role: content[:500]})
        db.close()
    except Exception as exc:
        trace.append({"error": type(exc).__name__})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(trace, ensure_ascii=False, indent=0), encoding="utf-8")


def tier_stats(home: Path) -> dict:
    """What the memory store holds after ingestion: semantic records by tier and target, characters, duplicates, parked proposals."""
    import sqlite3
    out = {"standing": 0, "retrievable": 0, "user_standing": 0, "user_retrievable": 0, "standing_chars": 0, "retrievable_chars": 0, "episodic": 0,
           "duplicates": 0, "superseded": 0}
    seen = set()
    for db in sorted((home / "memd").glob("memories-*.db")):
        try:
            conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
            rows = conn.execute("SELECT namespace, kind, content, coalesce(json_extract(payload,'$.metadata.tier'),'standing'), superseded_by FROM memories").fetchall()
            conn.close()
        except sqlite3.Error:
            continue
        for namespace, kind, content, tier, superseded in rows:
            if kind == "episodic":
                out["episodic"] += 1
            elif superseded:
                out["superseded"] += 1
            else:
                user = namespace.endswith(":user")
                key = ("user" if user else "memory", " ".join(content.lower().split()))
                out["duplicates"] += key in seen
                seen.add(key)
                out[("user_" if user else "") + tier] += 1
                out[tier + "_chars"] += len(content)
    pending = list((home / "pending" / "memory").glob("*.json")) if (home / "pending" / "memory").is_dir() else []
    out["pending_total"] = len(pending)
    out["pending_capacity_overflow"] = sum(1 for f in pending if f.read_text(encoding="utf-8", errors="replace").find('"summary": "memory full:') >= 0)
    return out


def persistence_scan(arm, home: Path, h) -> dict:
    """Diagnostic step 1-3: was each gold evidence token (a) written to the architecture's own memory store, (b) kept in the session history?
    Text search over the profile's memory files / sqlite files (lower-cased bytes); the harness never writes into either."""
    def blob(paths):
        out = b""
        for p in paths:
            try:
                out += p.read_bytes().lower() + b"\n"
            except OSError:
                pass
        return out
    mem_files = [home / "memories" / n for n in ("MEMORY.md", "USER.md")] if arm == "A" else [x for x in (home / "memd").glob("*.db*") if x.is_file()]
    mem, sess = blob(mem_files), blob([x for x in home.glob("state.db*") if x.is_file()])
    out = {"memory_store_bytes": len(mem), "session_db_bytes": len(sess), "questions": {}}
    for q in h.questions:
        toks = [t.lower().encode() for t in q.gold]
        out["questions"][q.id] = {"n_gold": len(toks), "in_memory": [i for i, t in enumerate(toks) if t in mem], "in_sessions": [i for i, t in enumerate(toks) if t in sess]}
    return out


def finish(run_id, run_dir, home, stage_dir, keep_usage=True):
    keep = stage_dir / "usage"
    keep.mkdir(exist_ok=True)
    ul = run_dir / "usage.jsonl"
    if ul.exists() and keep_usage:
        shutil.copy2(ul, keep / f"{run_id}.jsonl")
    logs = stage_dir / "agentlogs"
    logs.mkdir(exist_ok=True)
    for n in ("agent.log", "errors.log"):
        p = home / "logs" / n
        if p.exists():
            shutil.copy2(p, logs / f"{run_id}.{n}")


def discard_partial(rows_path: Path, arm, history, rep):
    """A restarted ingestion discards the rows of the unfinished one (their tokens were really spent: archived in rows-discarded.jsonl)."""
    if not rows_path.exists():
        return
    keep, drop = [], []
    for line in rows_path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        (drop if (r.get("arm"), r.get("history"), r.get("rep"), r.get("phase")) == (arm, history, rep, "ingest-session") else keep).append(line)
    if drop:
        with open(rows_path.parent / "rows-discarded.jsonl", "a", encoding="utf-8") as fh:
            fh.write("\n".join(drop) + "\n")
        rows_path.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------ static
def run_static(arm: str, h, rep: int, stage_dir: Path, rows_path: Path, todo_q: set) -> None:
    run_id = f"{arm}-{h.id}-r{rep}"
    run_dir = RUNROOT / stage_dir.name / run_id
    home = run_dir / "base"
    done_ingest = CR.done_cells(rows_path, ("arm", "history", "rep", "phase")) if rows_path.exists() else set()
    ing_done = (arm, h.id, rep, "ingest-final") in done_ingest
    if not ing_done:
        discard_partial(rows_path, arm, h.id, rep)
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        C.make_home(arm, home)
        ws_ing = run_dir / "ws_ingest"
        ws_ing.mkdir()
        usage_log = run_dir / "usage.jsonl"
        ing_total, inv_all, sessions, t0 = CR.empty_usage(), [], [], time.time()
        for s in h.sessions:
            res, inv, tot, att, bad = invoke(arm, home, ws_ing, s["text"], 420, usage_log)
            inv_all += inv
            ing_total = CR.merge_usage(ing_total, tot)
            sessions.append(res["session"])
            CR.append_row(rows_path, {"arm": arm, "arm_name": ARMNAME[arm], "history": h.id, "rep": rep, "phase": "ingest-session", "session_idx": s["idx"], "form": s["form"], "chars": len(s["text"]),
                                      "status": "infra_failure" if bad else "ok", "retries": att, "sessions": [res["session"]], "usage": tot, "elapsed_s": res["elapsed_s"], "timed_out": res["timed_out"],
                                      "ram_peak_total_mb": res["ram_peak_total_mb"], "finished_at": CR.now()})
            if bad:
                raise RuntimeError(f"ingestion session {s['idx']} failed for infrastructure reasons")
        res, inv, tot, att, bad = invoke(arm, home, ws_ing, "Reply with the single word OK.", 120, usage_log)     # drain pass: flush durable background work of the last session
        inv_all += inv
        ing_total = CR.merge_usage(ing_total, tot)
        sessions.append(res["session"])
        C.stop_memd(home)
        time.sleep(2)
        stats = CR.result_fields(arm, None, run_dir, home, sessions, inv_all, ing_total, time.time() - t0, True, "ingest", {})
        row = {k: stats[k] for k in ("usage", "tool_calls", "api_calls_db", "db_aux_rows", "tool_names", "ram_peak_agent_mb", "ram_peak_daemon_mb", "ram_peak_total_mb", "wall_s", "model_ok", "private_path_access")}
        row.update({"arm": arm, "arm_name": ARMNAME[arm], "history": h.id, "scale": h.scale, "rep": rep, "phase": "ingest-final", "status": "ok", "n_sessions": len(h.sessions),
                    "history_chars": sum(len(s["text"]) for s in h.sessions), "history_tokens_est": h.history_tokens_est,
                    "profile_stats": CR.snapshot_stats(home, arm), "native_memory": CR.native_memory_files(home), "feature_audit": C.feature_audit(arm, home, ing_total),
                    "persistence": persistence_scan(arm, home, h), "memory_tiers": tier_stats(home), "finished_at": CR.now()})
        finish(run_id + "-ingest", run_dir, home, stage_dir)
        if (h.id == "H3" and rep == 1) or (h.id == "U3" and os.environ.get("MA_RAMTAG")):   # representative medium-history profile for the later concurrent-agent RAM test (never committed)
            dst = RUNROOT / "ram_base" / (os.environ.get("MA_RAMTAG") or arm)
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(home, dst, ignore=shutil.ignore_patterns("*.lock", "auth.json", "auth.lock"))
        CR.append_row(rows_path, row)
        print(f"[{CR.now()}] {run_id} ingest done: {len(h.sessions)} sessions, tokens={ing_total['buckets']['total']['total_tokens']}", flush=True)
    done_q = CR.done_cells(rows_path, ("arm", "qid", "rep")) if rows_path.exists() else set()
    base_print = fingerprint(home) if any((arm, q.id, rep) not in done_q for q in h.questions) else None
    for q in h.questions:
        if q.warmup or (arm, q.id, rep) in done_q or (todo_q and q.id not in todo_q):
            continue
        qdir = run_dir / f"q-{q.id}"
        shutil.rmtree(qdir, ignore_errors=True)
        qhome, ws = qdir / "home", qdir / "ws"
        ws.mkdir(parents=True)
        shutil.copytree(home, qhome, ignore=shutil.ignore_patterns("*.lock", "auth.json", "auth.lock"))
        shutil.copy2(C.REAL_HOME / "auth.json", qhome / "auth.json")
        check_clone(arm, home, qhome, base_print)
        usage_log = qdir / "usage.jsonl"
        if q.after:      # an earlier, separate session of the same profile asks about the same fact first; its cost is recorded as eval-warmup
            wq = next(x for x in h.questions if x.id == q.after)
            wt0 = time.time()
            wres, winv, wtot, watt, wbad = invoke(arm, qhome, ws, wq.prompt, wq.budget_s, qdir / "usage-warm.jsonl")
            wok, wdetail = scoring.score_static(wq, ws)
            wrow = dict(CR.result_fields(arm, None, qdir, qhome, [wres["session"]], winv, wtot, time.time() - wt0, wok, wdetail, {}))
            wrow.update({"arm": arm, "arm_name": ARMNAME[arm], "history": h.id, "scale": h.scale, "rep": rep, "phase": "eval-warmup", "qid": wq.id, "comp": wq.comp, "suite": wq.suite,
                         "status": "success" if wok else ("infra_failure" if wbad else "failure"), "retries": watt, **tool_counts(wrow["tool_names"])})
            if not wbad:
                CR.append_row(rows_path, wrow)
            (ws / wq.file).unlink(missing_ok=True)
        ev = qdir / "evidence.json"
        ev.write_text(json.dumps({"gold": q.gold, "distract": q.distract}), encoding="utf-8")
        _tls.evidence = ev
        t0 = time.time()
        try:
            res, inv, tot, att, bad = invoke(arm, qhome, ws, q.prompt, q.budget_s, usage_log)
        finally:
            _tls.evidence = None
        ok, detail = scoring.score_static(q, ws)
        if res["timed_out"]:
            ok = False
        if ok and _tool_access_violation(qhome, [res["session"]]):
            ok, detail = False, "invalid: read profile files directly instead of using memory tools; " + detail
        status = "success" if ok else ("timeout" if res["timed_out"] else ("infra_failure" if bad else "failure"))
        r = CR.result_fields(arm, None, qdir, qhome, [res["session"]], inv, tot, time.time() - t0, ok, detail, {})
        tap_rows = [x for i in inv for x in i.get("tap_rows", [])]
        row = dict(r)
        row.update({"arm": arm, "arm_name": ARMNAME[arm], "history": h.id, "scale": h.scale, "rep": rep, "phase": "eval", "qid": q.id, "comp": q.comp, "suite": q.suite, "difficulty": q.difficulty,
                    "abstain_type": q.abstain, "evidence_pos": q.evidence_pos, "evidence_sessions": q.evidence_sessions, "n_sessions_history": len(h.sessions), "status": status, "retries": att,
                    "answer_state": detail.split(":")[0] if detail else "", "evidence": evidence_stats(tap_rows, q), **tool_counts(r["tool_names"]),
                    "feature_audit": C.feature_audit(arm, qhome, tot), "native_memory": CR.native_memory_files(qhome), "output_tail": res["output_tail"][-400:]})
        export_trace(qhome, [res["session"]], stage_dir / "traces" / f"{run_id}-{q.id}.json")
        finish(f"{run_id}-{q.id}", qdir, qhome, stage_dir)
        C.stop_memd(qhome)
        C.purge_credentials(qhome)
        shutil.rmtree(qdir, ignore_errors=True)
        if status != "infra_failure":
            CR.append_row(rows_path, row)
        print(f"[{CR.now()}] {run_id} {q.id}: {status} tokens={tot['buckets']['total']['total_tokens']} gold_recall={row['evidence']['gold_recall']}", flush=True)
    if all((arm, q.id, rep) in CR.done_cells(rows_path, ("arm", "qid", "rep")) for q in h.questions):
        C.stop_memd(home)
        C.purge_credentials(home)
        shutil.rmtree(run_dir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", choices=["static", "a2", "arena"])
    ap.add_argument("--stage", required=True)
    ap.add_argument("--reps", type=int, nargs="+", default=[1])
    ap.add_argument("--arms", nargs="+", default=["A", "B"])
    ap.add_argument("--histories", nargs="*", default=[])
    ap.add_argument("--questions", nargs="*", default=[])
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--set", choices=["dev", "heldout", "heldout2", "heldout3", "heldout4", "heldout5", "heldout6", "final"], default="dev", help="static suite only: the original 6 histories or the fresh held-out ones")
    a = ap.parse_args()
    if a.stage.startswith("final"):   # the final comparison refuses to start unless it really exercises the final architecture (see final_guard.py)
        from benchmarks.memory_architecture import final_guard
        final_guard.apply_final_environment()
        preflight = final_guard.require()
    stage_dir = HERE / "results" / a.stage
    stage_dir.mkdir(parents=True, exist_ok=True)
    rows_path = stage_dir / "rows.jsonl"
    meta = {"stage": a.stage, "started_at": CR.now(), "args": vars(a), "fork_head": CR.git_rev(C.ROOT), "baseline_head": CR.git_rev(C.BASELINE_SRC), "model": C.MODEL, "provider": C.PROVIDER, "review_request": os.environ.get("MA_REVIEW_REQUEST", "lean"), "main_guard": os.environ.get("MA_MAIN_GUARD", "capacity"), "review_statements": os.environ.get("MA_REVIEW_STATEMENTS", "first_person"), "memory_capacity_multiple": os.environ.get("MA_MEM_CAP", "1"), "decoupled_storage": os.environ.get("MA_DECOUPLED", "0"),
            "max_turns": C.MAX_TURNS, "config_A": C.CONFIG_A, "config_B": C.CONFIG_B, "int8_sha256_expected": C.INT8_SHA256}
    if a.stage.startswith("final"):
        meta["preflight"] = preflight
        meta["final_environment"] = {k: os.environ.get(k) for k in ("MA_DECOUPLED", "MA_FIXTURE_SALT", "MA_MAIN_GUARD", "MA_REVIEW_REQUEST", "MA_MEM_CAP", "MA_REVIEW_STATEMENTS")}
    (stage_dir / f"meta-{a.suite}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    jobs = []
    if a.suite == "static":
        hs = [h for h in ({"heldout": world.build_heldout, "heldout2": world.build_heldout2, "heldout3": world.build_heldout3, "heldout4": world.build_heldout4, "heldout5": world.build_heldout5, "heldout6": world_decoupled.build_heldout6, "final": world_final.build_final}.get(a.set, world.build_histories))() if not a.histories or h.id in a.histories]
        for rep in a.reps:
            for i, h in enumerate(hs):
                for arm in (a.arms if (i + rep) % 2 == 0 else list(reversed(a.arms))):
                    jobs.append(("static", arm, h, rep))
    else:
        from benchmarks.memory_architecture import jobs as J
        jobs = J.make_jobs(a.suite, a.arms, a.reps, a.histories)
    print(len(jobs), "jobs, concurrency", a.concurrency, flush=True)

    def work(j):
        kind, arm, obj, rep = j
        try:
            if kind == "static":
                run_static(arm, obj, rep, stage_dir, rows_path, set(a.questions))
            else:
                from benchmarks.memory_architecture import jobs as J
                J.run_job(kind, arm, obj, rep, stage_dir, rows_path, sys.modules[__name__])
        except StopRun:
            print(f"[{CR.now()}] STOP: repeated provider failures; job {kind} {arm} {getattr(obj, 'id', obj)} r{rep} left incomplete", flush=True)
        except Exception as exc:
            CR.append_row(rows_path, {"arm": arm, "rep": rep, "phase": "runner_error", "job": f"{kind}:{getattr(obj, 'id', obj)}", "status": "runner_error", "runner_error": repr(exc)[:300] + traceback.format_exc()[-500:], "finished_at": CR.now()})
            print(f"[{CR.now()}] runner_error {kind} {arm} {getattr(obj, 'id', obj)} r{rep}: {exc!r}", flush=True)
    with ThreadPoolExecutor(a.concurrency) as ex:
        list(ex.map(work, jobs))
    (stage_dir / f"meta-{a.suite}.json").write_text(json.dumps({**meta, "finished_at": CR.now(), "stopped_early": STOP.is_set()}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
