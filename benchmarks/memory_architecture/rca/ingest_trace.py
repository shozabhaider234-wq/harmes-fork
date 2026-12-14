"""Ingest held-out histories with the optimized (lean) arm and keep a per-session TRACE (every tool call with its arguments and result,
the assistant text) next to the HTTP usage log, so each main-agent memory call can be classified and priced.

  python -m benchmarks.memory_architecture.rca.ingest_trace --out ingest-trace --set heldout2 --histories Y1 Y2 [--flag NAME=VALUE ...]
"""
import argparse, json, shutil, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from benchmarks.memory_architecture import runner as R, world
from benchmarks.complete_architecture import common as C, runner as CR

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--set", default="heldout2", choices=["dev", "heldout", "heldout2", "heldout3", "heldout4"])
ap.add_argument("--histories", nargs="+", required=True)
ap.add_argument("--concurrency", type=int, default=2)
a = ap.parse_args()
stage = R.HERE / "results" / a.out
(stage / "traces").mkdir(parents=True, exist_ok=True)
(stage / "usage").mkdir(exist_ok=True)
sets = {"dev": world.build_histories, "heldout": world.build_heldout, "heldout2": world.build_heldout2, "heldout3": world.build_heldout3}
if hasattr(world, "build_heldout4"):
    sets["heldout4"] = world.build_heldout4
hs = [h for h in sets[a.set]() if h.id in a.histories]


def work(h):
    run_dir = R.RUNROOT / a.out / h.id
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    home = run_dir / "home"
    C.make_home("B", home)
    ws = run_dir / "ws"; ws.mkdir()
    usage = stage / "usage" / f"B-{h.id}-ingest.jsonl"
    usage.unlink(missing_ok=True)
    for s in h.sessions:
        res, inv, tot, att, bad = R.invoke("B", home, ws, s["text"], 420, usage)
        R.export_trace(home, [res["session"]], stage / "traces" / f"{h.id}-s{s['idx']:02d}.json")
        print(f"[{CR.now()}] {h.id} session {s['idx']} tokens={tot['buckets']['total']['total_tokens']}", flush=True)
    res, inv, tot, att, bad = R.invoke("B", home, ws, "Reply with the single word OK.", 120, usage)
    C.stop_memd(home); time.sleep(2)
    # what the profile holds at the end: store records, parked proposals, standing-memory size per target, gold persistence
    import glob, sqlite3, json as _j
    from contextlib import closing
    (stage / "stores").mkdir(exist_ok=True)
    recs = []
    for dbp in glob.glob(str(home / "memd" / "memories-*.db")):
        with closing(sqlite3.connect(Path(dbp).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as c:
            for ns, payload in c.execute("SELECT namespace, payload FROM memories ORDER BY rowid"):
                r = _j.loads(payload); md = r.get("metadata") or {}
                recs.append({"content": r["content"], "kind": r.get("kind", "semantic"), "target": "user" if ns.endswith(":user") else "memory", "origin": md.get("write_origin", ""),
                             "created": r.get("created_at"), "history": md.get("history"), "superseded_by": r.get("superseded_by")})
    pend = [_j.loads(p.read_text(encoding="utf-8")) for p in sorted((home / "pending" / "memory").glob("*.json"))] if (home / "pending" / "memory").exists() else []
    chars = {}
    for r in recs:
        if r["kind"] == "semantic" and not r.get("superseded_by"):
            chars[r["target"]] = chars.get(r["target"], 0) + len(r["content"])
    (stage / "stores" / f"{h.id}.json").write_text(_j.dumps({"records": recs, "pending": pend, "semantic_chars": chars, "persistence": R.persistence_scan("B", home, h),
                                                           "db_bytes": sum(Path(x).stat().st_size for x in glob.glob(str(home / "memd" / "memories-*.db*"))),
                                                           "gold": {q.id: q.gold for q in h.questions}}, ensure_ascii=False, indent=0), encoding="utf-8")
    C.purge_credentials(home)
    for _ in range(10):
        shutil.rmtree(run_dir, ignore_errors=True)
        if not run_dir.exists(): break
        time.sleep(3)


with ThreadPoolExecutor(a.concurrency) as ex:
    list(ex.map(work, hs))
