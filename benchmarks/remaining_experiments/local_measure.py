"""Token-free memd measurements on throwaway databases: scale, RPC latency and shared-daemon RAM.

usage: python local_measure.py scale|agents|all
"""
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
MEMD_DIR = ROOT / "memd"
sys.path.insert(0, str(MEMD_DIR / "clients"))
from python.initial_context import build_initial_context  # noqa: E402
from python.memory_client import MemdClient  # noqa: E402

EXE = MEMD_DIR / "target-gnu" / "release" / "memd.exe"
MODEL = MEMD_DIR / "models" / "all-MiniLM-L6-v2"
ORT = MEMD_DIR / "onnxruntime" / "onnxruntime-win-x64-1.31.1" / "lib" / "onnxruntime.dll"
DATA = ROOT / "benchmarks" / "hermes_vs_memd" / "dataset" / "memories.jsonl"
WORK = Path("E:/AI_Project_Sem3/bench-tmp/scale")
OUT = Path(__file__).resolve().parent / "results"
SCOPE = {"namespace": "bench", "access_scope": "private"}
MB = 1024 * 1024


class Daemon:
    def __init__(self, db: Path):
        self.db, self.pipe = db, "memd-bench-" + uuid.uuid4().hex
        env = {**os.environ, "ORT_DYLIB_PATH": str(ORT),
               "PATH": str(MEMD_DIR / "msys2" / "mingw64" / "bin") + os.pathsep + os.environ["PATH"]}
        started = time.perf_counter()
        self.process = subprocess.Popen([str(EXE), "--pipe", self.pipe, "--store", str(db), "--model-dir", str(MODEL),
                                         "--ort-dylib", str(ORT)], env=env,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while True:
            try:
                with MemdClient(pipe_name=self.pipe, timeout=1) as client:
                    client.ping()
                break
            except Exception:
                if self.process.poll() is not None or time.perf_counter() - started > 60:
                    raise RuntimeError("daemon did not start")
                time.sleep(0.02)
        self.startup_ms = (time.perf_counter() - started) * 1000

    def client(self) -> MemdClient:
        return MemdClient(pipe_name=self.pipe, timeout=600)

    def memory(self) -> dict:
        info = psutil.Process(self.process.pid).memory_full_info()
        return {"working_set_mb": round(info.rss / MB, 1), "private_mb": round(info.uss / MB, 1)}

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=20)


def timed(call):
    started = time.perf_counter()
    value = call()
    return (time.perf_counter() - started) * 1000, value


def spread(samples) -> dict:
    ordered = sorted(samples)
    return {"n": len(ordered), "p50_ms": round(statistics.median(ordered), 2),
            "p95_ms": round(ordered[int(0.95 * (len(ordered) - 1))], 2), "max_ms": round(ordered[-1], 2)}


def entry(item) -> dict:
    return {"kind": "semantic", "content": item["content"], "tags": item["tags"], **SCOPE}


def queries(records, size, count=100):
    picked = random.Random(size).sample(range(size), min(count, size))
    out = []
    for index in picked:
        code = re.search(r"stable code (\d+)", records[index]["content"]).group(1)
        out.append((f"For project {index:05d}, what is its stable code and deployment region?", code))
    return out


def scale():
    records = [json.loads(line) for line in DATA.open(encoding="utf-8")]
    folder = WORK / uuid.uuid4().hex[:8]
    folder.mkdir(parents=True)
    daemon = Daemon(folder / "memories.db")
    result = {"cold_start_empty_ms": round(daemon.startup_ms, 1), "empty": daemon.memory(), "sizes": []}
    try:
        previous = 0
        for size in (100, 1000, 10000):
            with daemon.client() as client:
                stores = [timed(lambda item=item: client.store(entry(item)))[0] for item in records[previous:size]]
                previous = size
                row = {"records": size, "store": spread(stores), "ingest_seconds": round(sum(stores) / 1000, 1),
                       "ping": spread([timed(client.ping)[0] for _ in range(200)])}
                # k=10 is the plugin's default.
                for k, count in ((20, 100), (10, 100)):
                    times, first, within = [], 0, 0
                    for question, code in queries(records, size, count):
                        ms, hits = timed(lambda: client.retrieve(question, k=k, scope=SCOPE, mode="hybrid"))
                        times.append(ms)
                        texts = [hit["entry"].get("content") or hit["entry"].get("text") or "" for hit in hits]
                        first += bool(texts) and code in texts[0]
                        within += any(code in text for text in texts)
                    row[f"retrieve_k{k}"] = {**spread(times), "queries": len(times), "hit_at_1": first,
                                             f"hit_at_{k}": within}
            fresh = []
            for _ in range(30):
                def connect_and_ping():
                    with daemon.client() as once:
                        once.ping()
                fresh.append(timed(connect_and_ping)[0])
            row["new_connection_ping"] = spread(fresh)
            with daemon.client() as client:
                try:
                    ms, rows = timed(lambda: client.inventory(SCOPE))
                    row["inventory"] = {"ok": True, "ms": round(ms, 1), "records": len(rows)}
                except Exception as exc:
                    row["inventory"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
            with daemon.client() as client:
                try:
                    ms, (_, receipt) = timed(lambda: build_initial_context(client, SCOPE, token_budget=2000,
                                                                          updates_delivered=True))
                    row["startup_list"] = {"ms": round(ms, 1), **{key: receipt[key] for key in (
                        "token_count", "selected_count", "retrieved_count", "generation_method", "truncated")}}
                except Exception as exc:
                    row["startup_list"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
            row["daemon_memory"] = daemon.memory()
            row["disk_mb"] = round(sum(p.stat().st_size for p in folder.iterdir()) / MB, 2)
            daemon.stop()
            daemon = Daemon(folder / "memories.db")
            row["restart_ms"] = round(daemon.startup_ms, 1)
            row["daemon_memory_after_restart"] = daemon.memory()
            result["sizes"].append(row)
            print(json.dumps(row), flush=True)
            if size == 1000:
                daemon.stop()
                shutil.copytree(folder, WORK / "db-1000", dirs_exist_ok=True)
                daemon = Daemon(folder / "memories.db")
    finally:
        daemon.stop()
    return result


def worker(pipe: str, seconds: float, size: int, seed: int, k: int):
    """One simulated agent: its own process and connection, querying continuously."""
    rng = random.Random(seed)
    with MemdClient(pipe_name=pipe, timeout=60) as client:
        client.ping()
        print("ready", flush=True)
        sys.stdin.readline()
        times, errors, end = [], 0, time.perf_counter() + seconds
        while time.perf_counter() < end:
            index = rng.randrange(size)
            try:
                times.append(timed(lambda: client.retrieve(
                    f"For project {index:05d}, what is its deployment region?", k=k, scope=SCOPE, mode="hybrid"))[0])
            except Exception:
                errors += 1
        rss = psutil.Process().memory_info().rss / MB
        print(json.dumps({"times": times, "errors": errors, "client_rss_mb": rss}), flush=True)


def agents():
    source = WORK / "db-1000"
    assert source.is_dir(), "run scale first"
    result = {"records": 1000, "shared": [], "separate": []}
    for count, k in ((1, 20), (5, 20), (10, 20), (20, 20), (1, 10), (10, 10)):
        folder = WORK / uuid.uuid4().hex[:8]
        shutil.copytree(source, folder)
        daemon = Daemon(folder / "memories.db")
        try:
            before = daemon.memory()
            procs = [subprocess.Popen([sys.executable, __file__, "worker", daemon.pipe, "15", "1000", str(i), str(k)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for i in range(count)]
            for proc in procs:
                assert proc.stdout.readline().strip() == "ready"
            connected = daemon.memory()
            for proc in procs:
                proc.stdin.write("go\n")
                proc.stdin.flush()
            peak = {"working_set_mb": 0.0, "private_mb": 0.0}
            end = time.time() + 15
            while time.time() < end:
                now = daemon.memory()
                peak = {key: max(peak[key], now[key]) for key in peak}
                time.sleep(0.2)
            reports = [json.loads(proc.communicate(timeout=90)[0]) for proc in procs]
            times = [t for report in reports for t in report["times"]]
            row = {"agents": count, "k": k, "daemon_idle": before, "daemon_connected": connected, "daemon_peak": peak,
                   "retrieve": spread(times), "per_second": round(len(times) / 15, 1),
                   "errors": sum(r["errors"] for r in reports),
                   "bare_client_rss_mb": round(statistics.mean(r["client_rss_mb"] for r in reports), 1)}
        finally:
            daemon.stop()
        result["shared"].append(row)
        print(json.dumps(row), flush=True)
    for count in (1, 5):
        daemons = []
        try:
            for _ in range(count):
                folder = WORK / uuid.uuid4().hex[:8]
                shutil.copytree(source, folder)
                daemons.append(Daemon(folder / "memories.db"))
            for daemon in daemons:
                with daemon.client() as client:
                    client.retrieve("deployment region of project 00001", k=20, scope=SCOPE, mode="hybrid")
            memory = [daemon.memory() for daemon in daemons]
            row = {"daemons": count, "total_working_set_mb": round(sum(m["working_set_mb"] for m in memory), 1),
                   "total_private_mb": round(sum(m["private_mb"] for m in memory), 1)}
        finally:
            for daemon in daemons:
                daemon.stop()
        result["separate"].append(row)
        print(json.dumps(row), flush=True)
    return result


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker(sys.argv[2], float(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6]))
    else:
        OUT.mkdir(exist_ok=True)
        machine = {"cpus": psutil.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / MB / 1024, 1)}
        for name, run in (("agents", agents), ("scale", scale)):
            if sys.argv[1] in (name, "all"):
                (OUT / f"{name}.json").write_text(json.dumps({"machine": machine, **run()}, indent=2), encoding="utf-8")
