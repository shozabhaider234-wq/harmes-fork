"""Shared infrastructure: arm profiles, real-CLI execution, usage-tap aggregation, resource sampling.

Both arms run the real `hermes chat -q` CLI of their own checkout. The only benchmark instrumentation is
`tap/sitecustomize.py`, identical for both arms (HTTP-level usage log + bounded drain of background threads).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ENVS = ROOT / "benchmarks" / "hermes_vs_memd" / "envs"
HX = {"A": ENVS / "upstream-py3140" / "Scripts" / "hermes.exe", "B": ENVS / "fork-py3140" / "Scripts" / "hermes.exe"}
BASELINE_SRC = Path(r"E:\AI_Project_Sem3\hermes-baseline")
PLUGIN = ROOT / "memd" / "clients" / "python"
MEMD_EXE = ROOT / "memd" / "target-gnu" / "release" / "memd.exe"
INT8_DIR = Path(r"E:\AI_Project_Sem3\bench-tmp\quant-models\int8")
INT8_SHA256 = "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1"
ORT = ROOT / "memd" / "onnxruntime" / "onnxruntime-win-x64-1.31.1" / "lib" / "onnxruntime.dll"
REAL_HOME = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes"
TAP = HERE / "tap"
MODEL = "gpt-6-luna"
PROVIDER = "openai-codex"
MAX_TURNS = 40

COMMON_AGENT = f"agent:\n  max_turns: {MAX_TURNS}\n  reasoning_effort: medium\n"
CONFIG_A = f"model:\n  provider: {PROVIDER}\n  default: {MODEL}\n{COMMON_AGENT}"
CONFIG_B = (
    f"model:\n  provider: {PROVIDER}\n  default: {MODEL}\n{COMMON_AGENT}"
    # memd/optimized/config.yaml (consolidated optimized memory architecture)
    "memory:\n  provider: hermes-memd\n  save_mode: background\n  selective_review: true\n  nudge_interval: 5\n"
    "  review_reconcile: llm\n  review_stop: single\n"
    "  compact_initial_context:\n    enabled: true\n    single_tool_when_complete: true\n    single_tool: memd_memory\n"
    # trajectory-based procedural learning, defaults of the checkpoint (periodic_turns 10, session_end true)
    "learning:\n  provider: prime\n  prime:\n    enabled: true\n    scope: global\n    trajectory:\n      enabled: true\n"
)


def make_home(arm: str, home: Path) -> None:
    """Fresh isolated profile. The Codex OAuth store is copied in for the run and removed by purge_home()."""
    home.mkdir(parents=True, exist_ok=False)
    for sub in ("runtime", "logs"):
        (home / sub).mkdir()
    (home / "config.yaml").write_text(CONFIG_A if arm == "A" else CONFIG_B, encoding="utf-8")
    if arm == "B":
        shutil.copytree(PLUGIN, home / "plugins" / "hermes-memd", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        runtime = home / "memd"
        (runtime / "lib").mkdir(parents=True)
        shutil.copy2(MEMD_EXE, runtime / "memd.exe")
        shutil.copy2(ORT, runtime / "lib" / "onnxruntime.dll")
        shutil.copytree(INT8_DIR, runtime / "models" / "int8")
        memd = {"endpoint": f"pipe:hermes-cx-{uuid.uuid4().hex[:10]}", "namespace": "hermes", "top_k": 10,
                "token_budget": 1200, "safe_available_tokens": 1200,
                "detail_budgets": {"brief": 300, "normal": 700, "deep": 1000, "exhaustive": 1200},
                "minimum_utility_per_token": 0.0, "daemon_path": str(runtime / "memd.exe"),
                "model_dir": str(runtime / "models" / "int8"), "store_path": str(runtime / "memories.db"),
                "ort_dylib": str(runtime / "lib" / "onnxruntime.dll"), "task_prefetch": True}
        (home / "memd.json").write_text(json.dumps(memd, indent=2), encoding="utf-8")
    shutil.copy2(REAL_HOME / "auth.json", home / "auth.json")


def purge_credentials(home: Path) -> None:
    for name in ("auth.json", "auth.lock"):
        try:
            (home / name).unlink()
        except OSError:
            pass


def stop_memd(home: Path) -> None:
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() == "memd.exe" and str(home).lower() in " ".join(p.info["cmdline"] or []).lower():
                p.terminate()
        except psutil.Error:
            pass


def clean_env(home: Path, usage_log: Path) -> dict:
    env = os.environ.copy()
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE", "PYTHONPATH"):
        env.pop(k, None)
    env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / "runtime"), PYTHONPATH=str(TAP),
               CX_USAGE_LOG=str(usage_log), CX_DRAIN_TIMEOUT="300", PYTHONUTF8="1", NO_COLOR="1", RUSTUP_TOOLCHAIN="1.92.0-i686-pc-windows-gnu")
    return env


class Sampler(threading.Thread):
    """Samples RSS of the hermes process tree plus the shared memd daemon of this profile."""

    def __init__(self, root_pid: int, home: Path):
        super().__init__(daemon=True)
        self.root, self.home, self.stop_evt = root_pid, str(home).lower(), threading.Event()
        self.peak_agent = self.peak_daemon = self.peak_total = 0
        self.samples = 0

    def run(self):
        while not self.stop_evt.is_set():
            agent = daemon = 0
            try:
                root = psutil.Process(self.root)
                for p in [root, *root.children(recursive=True)]:
                    try:
                        agent += p.memory_info().rss
                    except psutil.Error:
                        pass
            except psutil.Error:
                pass
            for p in psutil.process_iter(["name", "cmdline"]):
                try:
                    if (p.info["name"] or "").lower() == "memd.exe" and self.home in " ".join(p.info["cmdline"] or []).lower():
                        daemon += p.memory_info().rss
                except psutil.Error:
                    pass
            self.peak_agent, self.peak_daemon = max(self.peak_agent, agent), max(self.peak_daemon, daemon)
            self.peak_total = max(self.peak_total, agent + daemon)
            self.samples += 1
            self.stop_evt.wait(1.0)


def _kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)


def run_hermes(arm: str, home: Path, ws: Path, args: list[str], timeout: float, usage_log: Path) -> dict:
    """One real `hermes chat` process. Returns raw facts; scoring is done by the caller."""
    env = clean_env(home, usage_log)
    t0 = time.time()
    proc = subprocess.Popen([str(HX[arm]), "chat", *args], cwd=ws, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    sampler = Sampler(proc.pid, home)
    sampler.start()
    timed_out = False
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc.pid)
        try:
            out, _ = proc.communicate(timeout=20)
        except Exception:
            out = ""
    sampler.stop_evt.set()
    m = re.search(r"--resume (\S+)", out or "")
    return {"rc": proc.returncode, "timed_out": timed_out, "elapsed_s": round(time.time() - t0, 1),
            "session": m.group(1) if m else None, "output_tail": (out or "")[-3000:],
            "ram_peak_agent_mb": round(sampler.peak_agent / 2**20, 1), "ram_peak_daemon_mb": round(sampler.peak_daemon / 2**20, 1),
            "ram_peak_total_mb": round(sampler.peak_total / 2**20, 1)}


# ---------------------------------------------------------------- usage aggregation
def read_tap(path: Path, since_line: int = 0) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        if i < since_line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def classify(rec: dict) -> str:
    """Attribute an LLM call to main / memory / learning / other. Uses request markers, thread and call site."""
    site = " ".join(rec.get("callsite") or []).lower()
    head = (rec.get("req_head") or "").lower()
    tname = (rec.get("tname") or "").lower()
    tools = rec.get("req_tools") or []
    if "trajectory" in tname or "learning" in tname or "prime" in site or "trajectory" in site or "learning" in site or "procedure" in site:
        return "learning"
    if "bg-review" in tname or "review" in site or "reconcil" in site or "memd" in site or "memory" in site and "relay_llm" not in site:
        return "memory"
    if tools and ("codex_runtime" in site or "relay_llm" in site or "conversation_loop" in site or "turn_" in site or not site):
        return "main"
    if "title" in site or "title" in head:
        return "other"
    if not tools:
        # tool-less structured calls: memory/learning plugin calls or housekeeping; decided by head text
        if any(w in head for w in ("memory", "memd", "fact", "reconcil", "extract")):
            return "memory"
        if any(w in head for w in ("learn", "procedur", "trajector", "outcome", "experience", "evaluat")):
            return "learning"
    return "other"


FIELDS = ("input_tokens", "cached_tokens", "uncached_input_tokens", "output_tokens", "reasoning_tokens", "total_tokens")


def norm(usage: dict | None) -> dict | None:
    """Codex Responses semantics (verified in smoke): input_tokens INCLUDES cached; output_tokens INCLUDES reasoning;
    total_tokens == input + output. Cached and reasoning are therefore sub-counts, never added again."""
    if not isinstance(usage, dict) or not isinstance(usage.get("input_tokens"), int):
        return None
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens")
    reasoning = (usage.get("output_tokens_details") or {}).get("reasoning_tokens")
    inp, out = usage["input_tokens"], usage.get("output_tokens", 0)
    return {"input_tokens": inp, "cached_tokens": cached, "uncached_input_tokens": inp - cached if isinstance(cached, int) else None,
            "output_tokens": out, "reasoning_tokens": reasoning, "total_tokens": usage.get("total_tokens", inp + out)}


def aggregate(rows: list[dict]) -> dict:
    calls = [r for r in rows if "usage" in r]
    buckets = {k: {"calls": 0, "usage_missing_calls": 0, **{f: 0 for f in FIELDS}, "latency_s": 0.0} for k in ("main", "memory", "learning", "other", "total")}
    for r in calls:
        if r.get("status") not in (200, 201):
            continue
        n, cls = norm(r.get("usage")), classify(r)
        for key in (cls, "total"):
            b = buckets[key]
            b["calls"] += 1
            b["latency_s"] += r.get("latency_s", 0)
            if n is None:
                b["usage_missing_calls"] += 1
                continue
            for f in FIELDS:
                if n.get(f) is not None:
                    b[f] += n[f]
    drains = [r for r in rows if r.get("event") == "drain"]
    errors = [r for r in calls if r.get("status") not in (200, 201)]
    return {"buckets": buckets, "http_errors": len(errors),
            "drain_waited_s": round(sum(d.get("waited_s", 0) for d in drains), 1),
            "drain_timeouts": sum(len(d.get("timed_out_threads") or []) for d in drains),
            "models": sorted({r.get("model") for r in calls if r.get("model")}),
            "req_models": sorted({r.get("req_model") for r in calls if r.get("req_model")}),
            "procedures_injected_calls": sum(bool(r.get("procedures_injected")) for r in calls),
            "prefetch_injected_calls": sum(bool(r.get("prefetch_injected")) for r in calls),
            "memd_tool_present_calls": sum("memd_memory" in (r.get("req_tools") or []) for r in calls),
            "native_memory_tool_present_calls": sum("memory" in (r.get("req_tools") or []) for r in calls)}


def session_stats(home: Path, session_ids: list[str]) -> dict:
    """Tool/api call counts from the profile's own session DB (cross-check, not the primary token source)."""
    out = {"tool_calls": 0, "api_calls": 0, "db_input": 0, "db_cache_read": 0, "db_output": 0, "db_aux_rows": []}
    try:
        db = sqlite3.connect(f"file:{(home / 'state.db').as_posix()}?mode=ro", uri=True, timeout=10)
        for sid in session_ids:
            r = db.execute("SELECT tool_call_count, api_call_count, input_tokens, cache_read_tokens, output_tokens FROM sessions WHERE id=?", (sid,)).fetchone()
            if r:
                out["tool_calls"] += r[0] or 0
                out["api_calls"] += r[1] or 0
                out["db_input"] += r[2] or 0
                out["db_cache_read"] += r[3] or 0
                out["db_output"] += r[4] or 0
            for task, calls, i, o in db.execute("SELECT task, api_call_count, input_tokens, output_tokens FROM session_model_usage WHERE session_id=? AND task!=''", (sid,)):
                out["db_aux_rows"].append({"task": task, "calls": calls, "input": i, "output": o})
        db.close()
    except Exception as exc:  # keep the row; mark the failure
        out["db_error"] = type(exc).__name__
    return out


def tool_names_used(home: Path, session_ids: list[str]) -> dict:
    """Counts of tool names called, and whether any tool call touched the benchmark's private directory."""
    names: dict[str, int] = {}
    leak = False
    try:
        db = sqlite3.connect(f"file:{(home / 'state.db').as_posix()}?mode=ro", uri=True, timeout=10)
        for sid in session_ids:
            for (tc,) in db.execute("SELECT tool_calls FROM messages WHERE session_id=? AND tool_calls IS NOT NULL", (sid,)):
                try:
                    for c in json.loads(tc):
                        fn = (c.get("function") or {}).get("name") or c.get("name")
                        names[fn] = names.get(fn, 0) + 1
                        if "complete_architecture" in json.dumps(c) or "hermes-baseline" in json.dumps(c):
                            leak = True
                except Exception:
                    pass
        db.close()
    except Exception:
        pass
    return {"tool_names": names, "private_path_access": leak}


def dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*") if path.exists() else []:
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total
