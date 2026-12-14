"""Retrieval latency of the memory tool actions on the preserved H3 profile (real daemon, real INT8 embeddings, cloned path).
Run with the fork venv python:  python -m benchmarks.memory_architecture.rca.latency"""
import json, os, shutil, statistics, sys, time
from pathlib import Path

src = Path("C:/Users/bench/AppData/Local/Temp/ma_runs/ram_base/B")
dst = Path("C:/Users/bench/AppData/Local/Temp/rca/latency-profile")
shutil.rmtree(dst, ignore_errors=True)
shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.lock", "auth.json"))
os.environ["HERMES_HOME"] = str(dst)
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from memd.clients.python.hermes_bridge import MemdMemoryProvider  # noqa: E402

p = MemdMemoryProvider()
p.initialize("lat-session", hermes_home=str(dst))
time.sleep(3)


def timed(args, n=7):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        out = p.handle_tool_call("memd_memory", args)
        ts.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(ts), 1), round(max(ts), 1), len(out)


cases = {
    "recall (targeted, k=10)": {"action": "recall", "query": "required reviewers for infra changes"},
    "recall (limit=100)": {"action": "recall", "query": "required reviewers for infra changes", "limit": 100},
    "history page 1 (5)": {"action": "history", "query": "Priya Raman hours Beacon"},
    "history page (25)": {"action": "history", "query": "Priya Raman hours Beacon", "limit": 25},
    "list (all matches, 25)": {"action": "list", "query": "Garnet tier sa-east-1"},
    "list count_only": {"action": "list", "query": "Garnet tier sa-east-1", "count_only": True},
}
print("median ms / max ms / result chars")
for name, args in cases.items():
    print(f"  {name:28s}", timed(args))
