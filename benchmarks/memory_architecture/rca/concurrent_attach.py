"""No-LLM reproduction of N agents attaching to ONE shared profile at the same moment.
Each child process loads the hermes-memd provider, builds the startup snapshot and runs one retrieval, like an agent start-up would.
Usage: python -m benchmarks.memory_architecture.rca.concurrent_attach --tag decoupled --n 10 --rounds 3"""
import argparse, json, os, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
RUNROOT = Path(os.environ.get("MA_RUNROOT", str(Path(os.environ.get("TEMP", "C:/Temp")) / "ma_runs")))

CHILD = r'''
import json, os, sys, time
t0 = time.time()
from pathlib import Path
home = Path(os.environ["HERMES_HOME"])
from hermes_constants import set_hermes_home_override
set_hermes_home_override(home)
out = {"pid": os.getpid()}
try:
    from plugins.memory import load_memory_provider
    p = load_memory_provider("hermes-memd")
    if p is None:
        raise RuntimeError("provider not loaded")
    p.initialize("attach-" + str(os.getpid()), hermes_home=home)
    _, state, config, scope, _ = p._binding()
    from memd.clients.python.hermes_bridge import MemdClient, endpoint_options
    from memd.clients.python.initial_context import build_initial_context
    with MemdClient(**endpoint_options(config["endpoint"])) as c:
        text, receipt = build_initial_context(c, scope, token_budget=1500, updates_delivered=True, memd_only=True)
        hits = c.retrieve("which service listens on which port", k=5, scope=scope, mode="hybrid")
    out.update(ok=True, snapshot_tokens=receipt["token_count"], hits=len(hits))
except Exception as e:
    out.update(ok=False, error=f"{type(e).__name__}: {e}"[:300])
out["s"] = round(time.time() - t0, 2)
print("RESULT " + json.dumps(out))
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="decoupled")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--out", default=str(HERE / "concurrent_attach.json"))
    a = ap.parse_args()
    from benchmarks.complete_architecture import common as C
    base = RUNROOT / "ram_base" / a.tag
    results = []
    for rnd in range(a.rounds):
        home = RUNROOT / "attach_test" / f"{a.tag}-{rnd}" / "home"
        shutil.rmtree(home.parent, ignore_errors=True)
        shutil.copytree(base, home)
        env = C.clean_env(home, home.parent / "usage.jsonl")
        procs = [subprocess.Popen([sys.executable, "-c", CHILD], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", cwd=str(HERE.parents[2])) for _ in range(a.n)]
        rows = []
        for p in procs:
            o = p.communicate(timeout=300)[0]
            line = next((l for l in o.splitlines() if l.startswith("RESULT ")), None)
            rows.append(json.loads(line[7:]) if line else {"ok": False, "error": "no result: " + o[-200:]})
        import psutil
        daemons = [p for p in psutil.process_iter(["name", "cmdline"]) if (p.info["name"] or "").lower() == "memd.exe" and str(home).lower() in " ".join(p.info["cmdline"] or []).lower()]
        results.append({"round": rnd, "n": a.n, "ok": sum(r["ok"] for r in rows), "daemons": len(daemons), "errors": sorted({r.get("error", "") for r in rows if not r["ok"]}), "max_s": max(r.get("s", 0) for r in rows)})
        print(json.dumps(results[-1]), flush=True)
        C.stop_memd(home)
        shutil.rmtree(home.parent, ignore_errors=True)
    Path(a.out).write_text(json.dumps(results, indent=1), encoding="utf-8")


main()
