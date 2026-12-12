"""Prepare the synthetic workload or run an isolated, real memd pilot."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
import uuid
import winreg
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DATA = HERE / "dataset"
RAW = HERE / "results" / "raw"
sys.path.insert(0, str(ROOT / "memd" / "clients" / "python"))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def rust_version() -> str:
    """Report the compiler when available; a prebuilt memd executable needs no rustc."""
    compiler = shutil.which("rustc")
    if not compiler:
        return "unavailable (rustc not on PATH)"
    try:
        result = subprocess.run([compiler, "--version"], capture_output=True, text=True, check=False)
    except OSError:
        return "unavailable (rustc could not be started)"
    return result.stdout.strip() if result.returncode == 0 else "unavailable (rustc --version failed)"


def hardware_facts() -> dict:
    facts = {"os": platform.platform(), "python": platform.python_version(),
             "logical_processors": os.cpu_count(), "physical_cores": None, "cpu_model": None,
             "total_ram_bytes": None}
    if os.name == "nt":
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                facts["cpu_model"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        ("total_phys", ctypes.c_ulonglong), ("avail_phys", ctypes.c_ulonglong),
                        ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong),
                        ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong),
                        ("avail_extended", ctypes.c_ulonglong)]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if ctypes.WinDLL("kernel32", use_last_error=True).GlobalMemoryStatusEx(ctypes.byref(status)):
            facts["total_ram_bytes"] = int(status.total_phys)
    return facts


def prepare_dataset() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    questions = []
    with (DATA / "memories.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for i in range(10_000):
            record = {
                "id": f"synthetic-{i:05d}",
                "content": (f"Project {i:05d} uses component {i % 73:02d}; its deployment region is "
                            f"region-{i % 19:02d}, owner team-{i % 11:02d}, and stable code {100_000 + i}."),
                "category": "fact",
                "tags": [f"project-{i:05d}", f"component-{i % 73:02d}"],
                "metadata": {"dataset_id": f"synthetic-{i:05d}", "scope": "benchmark"},
            }
            out.write(json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n")
            if i in (7, 99, 999, 4_999, 9_999):
                questions.append({
                    "id": f"exact-{i:05d}", "type": "exact_fact",
                    "question": f"For project {i:05d}, what is its stable code and deployment region?",
                    "expected_answer": f"{100_000 + i}; region-{i % 19:02d}",
                    "relevant_ids": [f"synthetic-{i:05d}"],
                })
    (DATA / "questions.jsonl").write_text(
        "".join(json.dumps(q, separators=(",", ":"), ensure_ascii=False) + "\n" for q in questions),
        encoding="utf-8",
    )
    (DATA / "README.md").write_text(
        "# Synthetic benchmark dataset\n\n"
        "Generated deterministically by `run_benchmark.py --prepare-dataset`. "
        "Contains 10,000 non-sensitive synthetic project facts and five exact-answer queries. "
        "The 100, 1,000, and 10,000-record datasets are prefixes of `memories.jsonl`.\n",
        encoding="utf-8",
    )


def daemon_rss_bytes(pid: int) -> int | None:
    if os.name != "nt":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
    psapi.GetProcessMemoryInfo.argtypes = (ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong)
    psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    handle = kernel.OpenProcess(0x0400, False, pid)
    if not handle:
        return None
    try:
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return int(counters.WorkingSetSize)
    finally:
        kernel.CloseHandle(handle)


def run_memd_pilot(args: argparse.Namespace) -> dict:
    from memory_client import MemdClient

    exe = args.memd_exe.resolve()
    model_dir = args.model_dir.resolve()
    ort = args.ort_dylib.resolve()
    if not exe.is_file() or not model_dir.is_dir() or not ort.is_file():
        raise FileNotFoundError("Pilot requires existing --memd-exe, --model-dir, and --ort-dylib paths")

    RAW.mkdir(parents=True, exist_ok=True)
    run_id = f"pilot-{datetime.now().strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
    out = RAW / run_id
    out.mkdir()
    pipe = "hermes-bench-" + uuid.uuid4().hex[:12]
    store = out / "memories.db"
    stdout = (out / "memd.stdout.log").open("w", encoding="utf-8")
    stderr = (out / "memd.stderr.log").open("w", encoding="utf-8")
    command = [str(exe), "--pipe", pipe, "--store", str(store), "--model-dir", str(model_dir), "--ort-dylib", str(ort)]
    process = subprocess.Popen(command, cwd=ROOT, stdout=stdout, stderr=stderr)
    client = MemdClient(pipe_name=pipe, timeout=3)
    try:
        deadline = time.monotonic() + 90
        while True:
            if process.poll() is not None:
                raise RuntimeError(f"memd exited during startup ({process.returncode}); inspect {out}")
            try:
                client.ping()
                break
            except (OSError, TimeoutError, ConnectionError):
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"memd startup timed out; inspect {out}")
                time.sleep(0.25)

        measured = []
        rss = []
        questions = [json.loads(line) for line in (DATA / "questions.jsonl").read_text(encoding="utf-8").splitlines()]
        all_records = (DATA / "memories.jsonl").open(encoding="utf-8")
        corpus = [json.loads(line) for line in all_records]
        all_records.close()
        previous_size = 0
        for size in (100, 1_000, 10_000):
            records = corpus[previous_size:size]
            seed_ms = []
            for record in records:
                started = time.perf_counter()
                client.store(record)
                seed_ms.append((time.perf_counter() - started) * 1_000)
                sample = daemon_rss_bytes(process.pid)
                if sample is not None:
                    rss.append(sample)
            q = next(item for item in questions if item["relevant_ids"][0] == f"synthetic-{size - 1:05d}")
            started = time.perf_counter()
            hits = client.retrieve(q["question"], k=5)
            retrieval_ms = (time.perf_counter() - started) * 1_000
            hit_ids = [str(hit.get("id") or hit.get("entry", {}).get("id", "")) for hit in hits]
            measured.append({"dataset_size": size, "ingest_count": len(records),
                             "ingest_median_ms": statistics.median(seed_ms), "ingest_total_ms": sum(seed_ms),
                             "retrieval_ms": retrieval_ms, "retrieved_ids": hit_ids,
                             "expected_ids": q["relevant_ids"], "hit_at_5": bool(set(hit_ids) & set(q["relevant_ids"]))})
            previous_size = size
        return {"run_id": run_id, "status": "pilot_component_only", "started_at": utc_now(),
                "system": "B-memd-only", "provider_calls": 0, "provider": None, "model": None,
                "host": {**hardware_facts(), "rust": rust_version()},
                "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip(),
                "daemon_pid": process.pid, "daemon_working_set_peak_bytes": max(rss) if rss else None,
                "metrics": measured, "database_bytes": sum(p.stat().st_size for p in out.glob("memories.db*")),
                "limitations": ["memd component only; no Hermes agent or upstream comparison", "working set is daemon-only, not the full process tree"]}
    finally:
        client.close()
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        stdout.close()
        stderr.close()


def run_agent_task(args: argparse.Namespace) -> dict:
    """Run one real Hermes CLI query in a benchmark-local home; never auto-login."""
    cli, home = args.cli.resolve(), args.home.resolve()
    if not cli.is_file():
        raise FileNotFoundError(f"CLI executable not found: {cli}")
    if HERE not in home.parents:
        raise ValueError("--home must be a new isolated directory inside benchmarks/hermes_vs_memd")
    if not home.is_dir():
        raise FileNotFoundError(f"Isolated home must already exist and be configured: {home}")
    RAW.mkdir(parents=True, exist_ok=True)
    run_id = f"{args.system}-{datetime.now().strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
    out = RAW / run_id
    out.mkdir()
    expected_answer = None
    if args.question_id:
        question = next((item for item in (json.loads(line) for line in (DATA / "questions.jsonl").read_text(encoding="utf-8").splitlines())
                         if item.get("id") == args.question_id), None)
        if question is None:
            raise ValueError(f"Unknown synthetic question id: {args.question_id}")
        expected_answer = question["expected_answer"]
        prompt = ("Answer using the available memory. Return the requested fact only. "
                  "If the fact is unavailable, say it is unavailable.\nQuestion: " + question["question"])
    else:
        task_path = Path(args.task)
        prompt = task_path.read_text(encoding="utf-8") if task_path.is_file() else args.task
    prompt_path, stream_path, stderr_path = out / "prompt.txt", out / "stream.jsonl", out / "stderr.log"
    prompt_path.write_text(prompt, encoding="utf-8")
    env = os.environ.copy()
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY",
                 "HERMES_HOME", "HERMES_PROFILE"):
        env.pop(name, None)
    env["HERMES_HOME"] = str(home)
    command = [str(cli), "chat", "--query-file", str(prompt_path), "--format", "stream-json",
               "--provider", "openai-codex", "--model", "gpt-6-luna"]
    started_at, started = utc_now(), time.perf_counter()
    proc = subprocess.run(command, cwd=out, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=args.timeout, check=False)
    duration_ms = (time.perf_counter() - started) * 1_000
    stream_path.write_text(proc.stdout, encoding="utf-8")
    stderr_path.write_text(proc.stderr, encoding="utf-8")
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    reported_model = init.get("model") or result.get("model")
    usage = result.get("tokens") or result.get("usage")
    answer = str(result.get("text") or "")
    answer_correct = None if expected_answer is None else expected_answer.casefold() in answer.casefold()
    report = {"run_id": run_id, "system": args.system, "scenario": args.scenario,
              "repetition": args.repetition, "warmup": args.warmup, "provider": "openai-codex",
              "model_requested": "gpt-6-luna", "model_reported": reported_model,
              "model_matches": reported_model == "gpt-6-luna", "started_at": started_at,
              "duration_ms": duration_ms, "process_exit_code": proc.returncode,
              "reported_usage": usage, "response_text": answer, "expected_answer": expected_answer,
              "answer_correct": answer_correct,
              "successful": proc.returncode == 0 and reported_model == "gpt-6-luna" and bool(result),
              "measurements": [], "raw_stream": str(stream_path), "stderr_log": str(stderr_path),
              "limitations": ["process working set/tree RAM and all child token usage require separate collection"]}
    measurement = {"scenario": args.scenario, "system": args.system,
                   "task_completion_ms": duration_ms}
    if answer_correct is not None:
        measurement["answer_accuracy"] = int(answer_correct)
    if isinstance(usage, dict):
        aliases = {"input_tokens": ("input_tokens", "input", "prompt_tokens"),
                   "output_tokens": ("output_tokens", "output", "completion_tokens"),
                   "total_tokens": ("total_tokens", "total")}
        for target, keys in aliases.items():
            value = next((usage[key] for key in keys if isinstance(usage.get(key), (int, float))), None)
            if value is not None:
                measurement[target] = value
    report["measurements"].append(measurement)
    (out / "result.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not report["model_matches"]:
        raise RuntimeError(f"Expected gpt-6-luna; stream reported {reported_model!r}. Raw output: {stream_path}")
    print(out / "result.json")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-dataset", action="store_true")
    parser.add_argument("--host-info", action="store_true", help="print local host facts without reading user configuration")
    parser.add_argument("--pilot-memd", action="store_true", help="real, token-free Rust daemon pilot; not an A/B result")
    parser.add_argument("--memd-exe", type=Path)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--ort-dylib", type=Path)
    parser.add_argument("--agent-task", action="store_true", help="run one actual CLI call; incurs provider usage")
    parser.add_argument("--system", choices=("A", "B", "C"))
    parser.add_argument("--cli", type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--task", help="prompt text or path to a UTF-8 text file")
    parser.add_argument("--question-id", help="run one synthetic answer-key query instead of --task")
    parser.add_argument("--scenario", default="pilot")
    parser.add_argument("--repetition", type=int, default=1)
    parser.add_argument("--warmup", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    if args.prepare_dataset:
        prepare_dataset()
    if args.host_info:
        print(json.dumps({**hardware_facts(), "rust": rust_version()}, indent=2))
    if args.pilot_memd:
        if not all((args.memd_exe, args.model_dir, args.ort_dylib)):
            parser.error("--pilot-memd requires --memd-exe, --model-dir, and --ort-dylib")
        result = run_memd_pilot(args)
        path = RAW / result["run_id"] / "result.json"
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(path)
    if args.agent_task:
        if not all((args.system, args.cli, args.home)) or bool(args.task) == bool(args.question_id):
            parser.error("--agent-task requires --system, --cli, --home, and exactly one of --task or --question-id")
        run_agent_task(args)
    if not args.prepare_dataset and not args.host_info and not args.pilot_memd and not args.agent_task:
        parser.error("choose --prepare-dataset, --host-info, --pilot-memd, and/or --agent-task")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
