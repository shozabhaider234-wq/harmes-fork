"""Concurrent-agent resource test: N in {1,5,10} real `hermes chat -q` processes against copies of the same representative (medium-history) profile,
same question, same model. Measures the whole process tree + memd daemon(s); private memory (USS) is reported next to RSS so shared pages are
not double counted. Two topologies:
  isolated : every agent has its own profile copy (own memd daemon for arm B)
  shared   : all N agents use ONE profile (arm B: one shared memd daemon)
python ram_scale.py --arms A B --ns 1 5 10 --topologies isolated shared
"""
import argparse
import json
import os
import shutil
import statistics as st
import sys
import threading
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.complete_architecture import common as C  # noqa: E402
from benchmarks.memory_architecture import world, world_decoupled  # noqa: E402

C.TAP = HERE / "tap"
RUNROOT = Path(os.environ.get("MA_RUNROOT", str(Path(os.environ.get("TEMP", "C:/Temp")) / "ma_runs")))
Q = next(q for h in world_decoupled.build_heldout6() if h.id == "U3" for q in h.questions if q.comp == "D1")
if os.environ.get("RAM_QUESTION"):      # e.g. S3-B1 for the final comparison
    from benchmarks.memory_architecture import world_final
    Q = next(q for h in world_final.build_final() for q in h.questions if q.id == os.environ["RAM_QUESTION"])   # a question the representative U3 profile can answer


def mem_of(p):
    try:
        mi = p.memory_full_info()
        return mi.rss, getattr(mi, "uss", mi.rss)
    except (psutil.Error, OSError):
        try:
            return p.memory_info().rss, p.memory_info().rss
        except psutil.Error:
            return 0, 0


def wss_dir(cfg):
    d = cfg / "ws-warm"
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_config(tag, n, topo, out_rows, warm=False):
    arm = "A" if tag.split("-")[-1] == "A" else "B"      # a tag names the ingested profile: A, or a variant of arm B (frozen, capacity2, decoupled)
    base = RUNROOT / "ram_base" / tag
    if not base.exists():
        raise SystemExit(f"missing {base}: run static rep1 H3 ingestion first")
    cfg = RUNROOT / "ram_test" / f"{tag}-{topo}-{n}"
    shutil.rmtree(cfg, ignore_errors=True)
    homes = []
    for i in range(1 if topo == "shared" else n):
        h = cfg / f"home{i}"
        shutil.copytree(base, h)
        shutil.copy2(C.REAL_HOME / "auth.json", h / "auth.json")
        homes.append(h)
    if arm == "B":      # a profile whose plugin directory is incomplete silently runs without memory (seen after ram_base was damaged): refuse to measure it
        plug = {f.name for f in C.PLUGIN.iterdir() if f.is_file()}
        missing = plug - {f.name for f in (homes[0] / "plugins" / "hermes-memd").iterdir()}
        if missing:
            raise SystemExit(f"{base} plugin directory is missing {sorted(missing)}")
    if warm:      # one serial request first: with a rotating refresh token, N processes refreshing the shared auth.json at once is a credential race, not a memory property
        import subprocess as _sp
        w = _sp.run([str(C.HX[arm]), "chat", "-q", "Reply with the single word OK."], cwd=wss_dir(cfg), env=C.clean_env(homes[0], cfg / "usage-warm.jsonl"), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        print(f"warm-up exit {w.returncode}", flush=True)
    procs, wss = [], []
    for i in range(n):
        ws = cfg / f"ws{i}"
        ws.mkdir(parents=True)
        wss.append(ws)
    stop = threading.Event()
    peak = {"rss_total": 0, "uss_total": 0, "daemon_rss": 0, "daemon_uss": 0, "agent_rss": 0, "agent_uss": 0, "n_daemons": 0, "t": []}

    def sample():
        t0 = time.time()
        while not stop.is_set():
            agent_r = agent_u = dm_r = dm_u = nd = 0
            keys = [str(h).lower() for h in homes]
            roots = [p for p in procs if p.poll() is None]
            seen = {}       # pid -> (rss, uss) counted as agent; a daemon spawned by an agent is moved to the daemon bucket, never counted twice
            for pr in roots:
                try:
                    root = psutil.Process(pr.pid)
                    for p in [root, *root.children(recursive=True)]:
                        if p.pid in seen:
                            continue
                        r, u = mem_of(p)
                        seen[p.pid] = (r, u)
                        agent_r += r
                        agent_u += u
                except psutil.Error:
                    pass
            for p in psutil.process_iter(["name", "cmdline"]):
                try:
                    if (p.info["name"] or "").lower() == "memd.exe" and any(k in " ".join(p.info["cmdline"] or []).lower() for k in keys):
                        r, u = mem_of(p)
                        if p.pid in seen:
                            agent_r -= seen[p.pid][0]
                            agent_u -= seen[p.pid][1]
                        dm_r += r
                        dm_u += u
                        nd += 1
                except psutil.Error:
                    pass
            tot_r, tot_u = agent_r + dm_r, agent_u + dm_u
            for k, v in (("rss_total", tot_r), ("uss_total", tot_u), ("daemon_rss", dm_r), ("daemon_uss", dm_u), ("agent_rss", agent_r), ("agent_uss", agent_u), ("n_daemons", nd)):
                peak[k] = max(peak[k], v)
            peak["t"].append([round(time.time() - t0, 1), round(tot_r / 2**20, 1), round(tot_u / 2**20, 1)])
            stop.wait(1.0)
    import subprocess
    th = threading.Thread(target=sample, daemon=True)
    t0 = time.time()
    for i in range(n):
        home = homes[0 if topo == "shared" else i]
        env = C.clean_env(home, cfg / f"usage{i}.jsonl")
        procs.append(subprocess.Popen([str(C.HX[arm]), "chat", "-q", Q.prompt], cwd=wss[i], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace"))
    th.start()
    outs, ends = [], []
    for p in procs:
        try:
            outs.append(p.communicate(timeout=900)[0] or "")
        except Exception:
            p.kill()
            outs.append((p.communicate()[0] or "") + "\n[ram_scale: killed at 900s timeout]")
        ends.append(round(time.time() - t0, 1))
    wall = time.time() - t0
    diag = [{"agent": i, "returncode": procs[i].returncode, "finished_s": ends[i], "answer": (wss[i] / "answer.txt").exists(), "tail": outs[i][-600:]} for i in range(n)]
    stop.set()
    th.join(5)
    tokens = 0
    for i in range(n):
        for rec in C.read_tap(cfg / f"usage{i}.jsonl"):
            u = C.norm(rec.get("usage")) if "usage" in rec else None
            tokens += (u or {}).get("total_tokens", 0) or 0
    ok = sum(1 for ws in wss if (ws / "answer.txt").exists())
    from benchmarks.memory_architecture import scoring
    correct = sum(1 for ws in wss if scoring.score_static(Q, ws)[0])
    steady = [round(st.median(x[i] for x in peak["t"]), 1) if peak["t"] else 0 for i in (1, 2)]      # median over the run's samples
    db_bytes = sum(f.stat().st_size for h in homes for f in h.rglob("*") if f.is_file() and ".db" in f.name)
    row = {"arm": tag, "n_agents": n, "topology": topo, "wall_s": round(wall, 1), "answers_written": ok, "tokens": tokens, **{k: (round(v / 2**20, 1) if k != "n_daemons" and k != "t" else v) for k, v in peak.items() if k != "t"},
           "mb_per_agent_rss": round(peak["rss_total"] / 2**20 / n, 1), "mb_per_agent_uss": round(peak["uss_total"] / 2**20 / n, 1), "series_every_s": peak["t"][::5], "agents": diag, "answers_correct": correct, "agents_exit_0": sum(1 for d in diag if d["returncode"] == 0), "steady_rss_mb": steady[0], "steady_uss_mb": steady[1], "shared_mb_at_peak": round((peak["rss_total"] - peak["uss_total"]) / 2**20, 1), "db_bytes": db_bytes}
    out_rows.append(row)
    for h in homes[:1]:
        for sub in ("logs",):
            if (h / sub).exists():
                shutil.copytree(h / sub, HERE / "results" / "ram_diag" / f"{tag}-{topo}-{n}" / sub, dirs_exist_ok=True)
    for h in homes:
        C.stop_memd(h)
        C.purge_credentials(h)
    shutil.rmtree(cfg, ignore_errors=True)
    print(json.dumps({k: v for k, v in row.items() if k not in ("series_every_s", "agents")}), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", nargs="+", default=["A", "B"])
    ap.add_argument("--ns", type=int, nargs="+", default=[1, 5, 10])
    ap.add_argument("--topologies", nargs="+", default=["isolated", "shared"])
    ap.add_argument("--out", default="ram_scale")
    ap.add_argument("--warm", action="store_true", help="one serial warm-up request before the N concurrent agents (refreshes the shared token once)")
    a = ap.parse_args()
    rows = []
    out = HERE / "results" / f"{a.out}.json"
    for topo in a.topologies:
        for n in a.ns:
            for arm in a.arms:
                if topo == "shared" and n == 1:
                    continue
                run_config(arm, n, topo, rows, warm=a.warm)
                out.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
