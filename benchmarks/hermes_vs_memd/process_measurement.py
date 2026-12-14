"""Shared Windows working-set sampling and completion receipt for benchmark workers."""

from __future__ import annotations

import json
import os
import threading
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def sample_working_set(worker_pid: int, supporting_pids=()):
    # Sampling every descendant on Windows can block on provider subprocesses. The benchmark
    # only needs the worker and explicitly known supporting services (notably memd).
    support = {pid for pid in supporting_pids if pid and pid != worker_pid}
    process_roles = []
    worker_bytes = support_bytes = 0
    worker_count = support_count = 0
    for pid in sorted({worker_pid, *support}):
        try:
            process = psutil.Process(pid)
            name = process.name()
            working_set = process.memory_info().rss
            role = ("agent_worker" if pid == worker_pid else
                    "memd_daemon" if name.casefold() == "memd.exe" else
                    "provider_subprocess" if name.casefold() in {"codex.exe", "codex"} else
                    "supporting_process")
            process_roles.append({
                "pid": pid,
                "executable_name": name,
                "role": role,
                "working_set_bytes": working_set,
            })
            if pid == worker_pid:
                worker_bytes, worker_count = working_set, 1
            else:
                support_bytes += working_set
                support_count += 1
        except psutil.Error:
            continue
    return {
        "worker_working_set_bytes": worker_bytes or None,
        "supporting_working_set_bytes": support_bytes,
        "combined_working_set_bytes": worker_bytes + support_bytes if worker_bytes or support_bytes else None,
        "worker_process_count": worker_count,
        "supporting_process_count": support_count,
        "process_count": worker_count + support_count,
        "process_roles": process_roles,
    }


def run_measured_worker(command, *, cwd, env, ready_file, continue_file, done_file, finish_file,
                        supporting_pids=(), stdin_bytes=None, sample_interval_ms=50, measurement_file=None,
                        timeout_seconds=None):
    """Run one worker and capture idle, peak, post-task, and completion measurements."""
    started_at = _utc_now()
    started = time.perf_counter()
    deadline = started + timeout_seconds if timeout_seconds is not None else None
    process = subprocess.Popen(
        command, cwd=cwd, env=env,
        stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if stdin_bytes is not None:
        try:
            process.stdin.write(stdin_bytes)
        except BrokenPipeError:
            pass
        finally:
            process.stdin.close()
    samples = []
    sample_durations_ms = []
    sample_errors = []
    sample_state = {"started": None}
    sample_state_lock = threading.Lock()
    process_peaks = {}
    idle = post_task = None
    ready_seen = done_seen = False
    timed_out = False

    def stop_tree():
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    check=False, timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            return
        try:
            children = psutil.Process(process.pid).children(recursive=True)
        except psutil.Error:
            children = []
        for child in children:
            try:
                child.terminate()
            except psutil.Error:
                pass
        try:
            process.terminate()
        except OSError:
            pass
        _, alive = psutil.wait_procs(children, timeout=3)
        for child in alive:
            try:
                child.kill()
            except psutil.Error:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    # psutil calls can block on Windows process inspection. Keep them off the
    # deadline supervisor so a slow sample cannot extend a question indefinitely.
    sampling_stopped = threading.Event()

    def sample_loop():
        while not sampling_stopped.is_set() and process.poll() is None:
            sample_started = time.perf_counter()
            with sample_state_lock:
                sample_state["started"] = sample_started
            try:
                sample = sample_working_set(process.pid, supporting_pids)
                if sample["combined_working_set_bytes"] is not None:
                    samples.append(sample)
                    for proc in sample.get("process_roles", []):
                        previous = process_peaks.get(proc["pid"])
                        if previous is None or proc["working_set_bytes"] > previous["working_set_bytes"]:
                            process_peaks[proc["pid"]] = proc
            except Exception as exc:
                sample_errors.append(type(exc).__name__)
            finally:
                sample_durations_ms.append((time.perf_counter() - sample_started) * 1000)
                with sample_state_lock:
                    sample_state["started"] = None
            sampling_stopped.wait(sample_interval_ms / 1000)

    sampler = threading.Thread(target=sample_loop, name="benchmark-memory-sampler", daemon=True)
    sampler.start()

    def latest_sample():
        return samples[-1] if samples else None

    try:
        while process.poll() is None:
            remaining = None if deadline is None else deadline - time.perf_counter()
            if remaining is not None and remaining <= 0:
                timed_out = True
                with sample_state_lock:
                    active_sample_started = sample_state["started"]
                sampling_call_elapsed_ms = (
                    (time.perf_counter() - active_sample_started) * 1000
                    if active_sample_started is not None else None
                )
                stop_tree()
                break
            if idle is None and ready_file.exists():
                idle = latest_sample()
                ready_seen = True
                continue_file.touch()
            if post_task is None and done_file.exists():
                post_task = latest_sample()
                done_seen = True
                finish_file.touch()
            wait_seconds = sample_interval_ms / 1000
            if remaining is not None:
                wait_seconds = min(wait_seconds, remaining)
            try:
                process.wait(timeout=max(wait_seconds, 0.001))
            except subprocess.TimeoutExpired:
                pass
    finally:
        sampling_stopped.set()
        sampler.join(timeout=min(max(sample_interval_ms / 1000 * 2, 0.1), 1.0))
    process.wait()
    stopped_at = _utc_now()
    duration_ms = (time.perf_counter() - started) * 1000
    maxima = {}
    for key in ("worker_working_set_bytes", "supporting_working_set_bytes", "combined_working_set_bytes",
                "process_count", "worker_process_count", "supporting_process_count"):
        present = [s[key] for s in samples if s.get(key) is not None]
        maxima[key] = max(present) if present else None
    measurement = {
        "measurement_metric": "Windows working set via psutil memory_info().rss",
        "sampling_interval_ms": sample_interval_ms,
        "measurement_started_at": started_at,
        "measurement_stopped_at": stopped_at,
        "end_to_end_ms": duration_ms,
        "idle": idle,
        "peak": maxima,
        "post_task": post_task,
        "worker_exit_code": process.returncode,
        "timed_out": timed_out,
        "usage_status": "unknown_timeout" if timed_out else "receipt_pending",
        "ready_handshake_seen": ready_seen,
        "task_done_handshake_seen": done_seen,
        "worker_exited_normally": process.returncode == 0,
        "measurement_complete": bool(
            ready_seen and done_seen and idle and post_task and samples and process.returncode == 0
            and idle.get("worker_working_set_bytes") is not None
            and post_task.get("worker_working_set_bytes") is not None
            and maxima.get("worker_working_set_bytes") is not None
            and maxima.get("combined_working_set_bytes") is not None
        ),
        "sample_count": len(samples),
        "sampling_max_duration_ms": max(sample_durations_ms) if sample_durations_ms else None,
        "sampling_error_count": len(sample_errors),
        "sampling_error_types": sample_errors[:5],
        "sampling_in_progress_at_timeout": timed_out and sampling_call_elapsed_ms is not None,
        "sampling_call_elapsed_ms_at_timeout": sampling_call_elapsed_ms if timed_out else None,
        "process_peak_working_sets": sorted(
            process_peaks.values(), key=lambda p: (p["role"], p["executable_name"], p["pid"])),
    }
    if measurement_file is not None:
        path = Path(measurement_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(measurement, indent=2) + "\n", encoding="utf-8")
    return measurement


def assemble_worker_receipt(measurement, worker_receipt, *, synthetic=False):
    """Combine parent measurements with the worker's flushed, sanitized receipt."""
    usage = worker_receipt.get("usage_receipt") if isinstance(worker_receipt, dict) else None
    observation = worker_receipt.get("provider_usage_observation", {}) if isinstance(worker_receipt, dict) else {}
    raw_usage_complete = bool(
        observation.get("per_call_usage")
        and observation.get("provider_call_count") == (usage or {}).get("api_calls")
        and (observation.get("per_call_usage_reconciles_cumulative") is True
             or observation.get("per_call_usage_sum_reconciles") is True)
        and (observation.get("normalized") or {}).get("reported_total_matches_accounted") is True
    )
    worker_complete = (worker_receipt.get("synthetic_fixture_complete") is True if synthetic else bool(
        worker_receipt.get("correctness_complete") is True
        and worker_receipt.get("memory_source_verified") is True
    )) if isinstance(worker_receipt, dict) else False
    complete = bool(
        measurement.get("measurement_complete")
        and isinstance(worker_receipt, dict)
        and worker_receipt.get("worker_receipt_flushed") is True
        and isinstance(usage, dict) and usage.get("usage_available") is True
        and worker_complete
        and (synthetic or raw_usage_complete)
    )
    numeric_usage = any(isinstance(value, int) for value in (usage or {}).values())
    usage_status = ("observed" if usage and usage.get("usage_available") is True else
                    "partial" if numeric_usage else
                    "unknown_timeout" if measurement.get("timed_out") else "unknown")
    return {"measurement": measurement, "worker": worker_receipt,
            "receipt_complete": complete, "usage_status": usage_status, "synthetic": synthetic}
