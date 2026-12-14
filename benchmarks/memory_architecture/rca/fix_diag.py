"""Targeted diagnostic of the memory fixes on the preserved H3 profile (development set, NOT a scored benchmark).

Every question runs exactly as the corrected harness runs it: on a CLONE of the post-ingestion profile at a NEW path
(the situation that used to hide all memories). Only the memd plugin code differs per configuration:

  C  stable identity + restored ranked FTS5 history        (--plugin <worktree at 965915348e + identity>)
  D  C + paged history, list action, truncation flags, corrected snapshot/tool guidance   (--plugin memd/clients/python)

  python -m benchmarks.memory_architecture.rca.fix_diag --out fix-diag-D --plugin memd/clients/python
"""
import argparse, json, shutil, sys, time
from pathlib import Path
from benchmarks.memory_architecture import runner as R, world, scoring
from benchmarks.complete_architecture import common as C, runner as CR

PRISTINE = R.RUNROOT / "ram_base" / "B"

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--plugin", required=True, help="memd/clients/python directory whose code the profile's plugin copy is replaced with")
ap.add_argument("--questions", nargs="*")
a = ap.parse_args()
plugin_src = Path(a.plugin).resolve()
stage = R.HERE / "results" / a.out
stage.mkdir(parents=True, exist_ok=True)
rows_path = stage / "rows.jsonl"
h = {x.id: x for x in world.build_histories()}["H3"]
done = {json.loads(l)["qid"] for l in open(rows_path, encoding="utf-8")} if rows_path.exists() else set()
base = R.RUNROOT / a.out / "base"                       # the post-ingestion profile for this configuration (never run in)
if not base.exists():
    shutil.copytree(PRISTINE, base, ignore=shutil.ignore_patterns("*.lock", "auth.json", "auth.lock"))
    target = base / "plugins" / "hermes-memd"
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(plugin_src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
base_print = R.fingerprint(base)

for q in h.questions:
    if q.id in done or (a.questions and q.id not in a.questions):
        continue
    qdir = R.RUNROOT / a.out / q.id
    shutil.rmtree(qdir, ignore_errors=True)
    qhome, ws = qdir / "home", qdir / "ws"
    ws.mkdir(parents=True)
    shutil.copytree(base, qhome, ignore=shutil.ignore_patterns("*.lock", "auth.json", "auth.lock"))
    shutil.copy2(C.REAL_HOME / "auth.json", qhome / "auth.json")
    R.check_clone("A" if False else "B", base, qhome, base_print) if (base / "memd" / "identity.json").exists() else None
    ev = qdir / "evidence.json"; ev.write_text(json.dumps({"gold": q.gold, "distract": q.distract}), encoding="utf-8")
    R._tls.evidence = ev
    t0 = time.time()
    try:
        res, inv, tot, att, bad = R.invoke("B", qhome, ws, q.prompt, q.budget_s, qdir / "usage.jsonl")
    finally:
        R._tls.evidence = None
    ok, detail = scoring.score_static(q, ws)
    leak = R._tool_access_violation(qhome, [res["session"]])
    if ok and leak:
        ok, detail = False, "invalid: read profile files directly; " + detail
    r = CR.result_fields("B", None, qdir, qhome, [res["session"]], inv, tot, time.time() - t0, ok, detail, {})
    tap_rows = [x for i in inv for x in i.get("tap_rows", [])]
    b = tot["buckets"]["total"]
    row = {"qid": q.id, "comp": q.comp, "config": a.out, "success": ok, "detail": detail[:200], "status": "timeout" if res["timed_out"] else ("infra_failure" if bad else "ok"),
           "tokens": b["total_tokens"], "input_tokens": b["input_tokens"], "cached_tokens": b.get("cached_tokens", 0), "output_tokens": b["output_tokens"],
           "uncached_input": b["input_tokens"] - b.get("cached_tokens", 0), "wall_s": round(time.time() - t0, 1), "tool_names": r["tool_names"],
           "private_path_access": leak, "evidence": R.evidence_stats(tap_rows, q), "identity": (json.load(open(qhome / "memd" / "identity.json", encoding="utf-8")) if (qhome / "memd" / "identity.json").exists() else None)}
    R.export_trace(qhome, [res["session"]], stage / "traces" / f"{q.id}.json")
    C.stop_memd(qhome); C.purge_credentials(qhome)
    for _ in range(10):
        shutil.rmtree(qdir, ignore_errors=True)
        if not qdir.exists(): break
        time.sleep(3)
    if row["status"] != "infra_failure":
        CR.append_row(rows_path, row)
    print(f"[{CR.now()}] {a.out} {q.id}: ok={ok} {row['status']} tokens={row['tokens']} uncached={row['uncached_input']} gold_recall={row['evidence']['gold_recall']} tools={row['tool_names']} :: {detail[:90]}", flush=True)
C.stop_memd(base)
for _ in range(10):
    shutil.rmtree(base, ignore_errors=True)
    if not base.exists(): break
    time.sleep(3)
