"""Small controlled live diagnostic (NOT a scored benchmark run).

Re-asks the H3 questions of the preserved B-arm profile with the ONLY change being that the question runs at the
profile's original absolute path (so the path-derived memd namespace matches the stored records). The pristine
profile is restored over that path before every question, so questions stay isolated from each other.

  python -m benchmarks.memory_architecture.rca.live_diag --out rca-live-inplace [--questions H3-B1 ...]
"""
import argparse, json, shutil, sys, time, os
from pathlib import Path
from benchmarks.memory_architecture import runner as R, world, scoring
from benchmarks.complete_architecture import common as C, runner as CR

PRISTINE = R.RUNROOT / "ram_base" / "B"                              # post-ingestion H3 profile, never modified
ORIG = R.RUNROOT / "rep1-static" / "B-H3-r1" / "base"                # path the ingestion ran at (namespace hash 77f5fc...)

ap = argparse.ArgumentParser()
ap.add_argument("--out", default="rca-live-inplace")
ap.add_argument("--questions", nargs="*")
ap.add_argument("--variant", default="inplace", choices=["inplace", "fts_history", "fts_history_excl_self"])
a = ap.parse_args()
stage = R.HERE / "results" / a.out
stage.mkdir(parents=True, exist_ok=True)
rows_path = stage / "rows.jsonl"
h = {x.id: x for x in world.build_histories()}["H3"]
done = {json.loads(l)["qid"] for l in open(rows_path, encoding="utf-8")} if rows_path.exists() else set()
for q in h.questions:
    if q.id in done or (a.questions and q.id not in a.questions):
        continue
    for _ in range(10):                 # the daemon's DLL can stay locked for a moment after it exits
        shutil.rmtree(ORIG, ignore_errors=True)
        if not ORIG.exists():
            break
        time.sleep(3)
    shutil.copytree(PRISTINE, ORIG, ignore=shutil.ignore_patterns("*.lock", "auth.json", "auth.lock"))
    shutil.copy2(C.REAL_HOME / "auth.json", ORIG / "auth.json")
    if a.variant in ("fts_history", "fts_history_excl_self"):   # diagnostic only: patch the PROFILE-LOCAL plugin copy (the repo is untouched) so memd_memory.history uses Hermes' FTS5 search
        bridge = ORIG / "plugins" / "hermes-memd" / "hermes_bridge.py"
        src = bridge.read_text(encoding="utf-8")
        old = 'rows = db.execute("SELECT session_id,message_uid,substr(content,1,400) AS excerpt FROM messages WHERE instr(lower(content),lower(?))>0 ORDER BY id DESC LIMIT ?",(query,min(max(int(k),0),100))).fetchall()'
        new = ('from hermes_state import SessionDB as _SDB\n                _found = _SDB(db_path=get_hermes_home() / "state.db").search_messages(query, limit=min(max(int(k),0),100))\n'
               '                rows = [{"session_id": f["session_id"], "message_uid": f.get("message_uid"), "excerpt": (f.get("snippet") or f.get("content") or "")[:400]} for f in _found]')
        if a.variant == "fts_history_excl_self":   # Hermes' own session_search excludes the live session; without this the agent's previous history call is the top hit
            new = new.replace("limit=min(max(int(k),0),100)", "limit=100")   # scan wide: the live session's own tool results otherwise fill the top-20
            new += '\n                rows = [x for x in rows if x["session_id"] != state.get("session_id")][:min(max(int(k),0),100)]'
        assert old in src
        bridge.write_text(src.replace(old, new), encoding="utf-8")
    qdir = R.RUNROOT / a.out / q.id
    shutil.rmtree(qdir, ignore_errors=True)
    ws = qdir / "ws"; ws.mkdir(parents=True)
    ev = qdir / "evidence.json"; ev.write_text(json.dumps({"gold": q.gold, "distract": q.distract}), encoding="utf-8")
    R._tls.evidence = ev
    t0 = time.time()
    try:
        res, inv, tot, att, bad = R.invoke("B", ORIG, ws, q.prompt, q.budget_s, qdir / "usage.jsonl")
    finally:
        R._tls.evidence = None
    ok, detail = scoring.score_static(q, ws)
    r = CR.result_fields("B", None, qdir, ORIG, [res["session"]], inv, tot, time.time() - t0, ok, detail, {})
    tap_rows = [x for i in inv for x in i.get("tap_rows", [])]
    row = {"qid": q.id, "comp": q.comp, "config": "B-current-architecture-inplace-path" + ("+" + a.variant if a.variant != "inplace" else ""), "success": ok, "detail": detail[:200], "status": "timeout" if res["timed_out"] else ("infra_failure" if bad else "ok"),
           "tokens": tot["buckets"]["total"]["total_tokens"], "tool_names": r["tool_names"], "evidence": R.evidence_stats(tap_rows, q)}
    R.export_trace(ORIG, [res["session"]], stage / "traces" / f"{q.id}.json")
    C.stop_memd(ORIG); C.purge_credentials(ORIG)
    shutil.rmtree(qdir, ignore_errors=True)
    if row["status"] != "infra_failure":
        CR.append_row(rows_path, row)
    print(f"[{CR.now()}] {q.id}: ok={ok} {row['status']} tokens={row['tokens']} gold_recall={row['evidence']['gold_recall']} tools={row['tool_names']} :: {detail[:100]}", flush=True)
shutil.rmtree(ORIG, ignore_errors=True)
