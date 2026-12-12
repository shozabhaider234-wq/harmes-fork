"""Token-free Rust daemon scaling; bulk records use the daemon's direct store RPC."""

from __future__ import annotations

import json
import os
import importlib.util
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psutil

from pilot_prepare import FORK_PY, HERE, MEMD, PROFILES, ROOT, seed
from run_pilot_live import daemon_for


def main() -> int:
    run_id = "daemon-scaling-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = HERE / "results" / "raw" / run_id
    out.mkdir(parents=True)
    home = out / "profile-B"
    source = HERE / "dataset" / "memories.jsonl"
    records = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
    empty_data = out / "empty.jsonl"
    empty_data.write_text("", encoding="utf-8")
    receipt = {
        "run_id": run_id,
        "dataset": "deterministic synthetic generator prefix",
        "provider_calls": 0,
        "sampling_interval_ms": 50,
        "samples": [],
        "stages": [],
        "limitations": [
            "Working set is the complete memd process; component-level RSS attribution is unavailable.",
            "SQLite page counts and file sizes are reported; daemon SQLite cache bytes are not observable externally.",
        ],
    }
    result_path = out / "receipt.json"
    stop = threading.Event()
    sample_lock = threading.Lock()
    peak_rss = {"bytes": 0}
    sample_count = {"value": 0}
    process = None
    daemon_pid = None
    expected_executable = MEMD.resolve()
    owner_marker = str(home / "memd" / "memories.db").casefold()

    def save() -> None:
        result_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    def sampler() -> None:
        while not stop.wait(0.05):
            try:
                rss = process.memory_info().rss
            except (psutil.Error, AttributeError):
                continue
            with sample_lock:
                peak_rss["bytes"] = max(peak_rss["bytes"], rss)
                sample_count["value"] += 1

    def database_facts(db_path: Path) -> dict:
        facts = {"database_bytes": db_path.stat().st_size if db_path.exists() else 0,
                 "wal_bytes": Path(str(db_path) + "-wal").stat().st_size if Path(str(db_path) + "-wal").exists() else 0}
        import sqlite3
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            facts["record_count"] = connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            facts["page_count"] = connection.execute("PRAGMA page_count").fetchone()[0]
            facts["page_size"] = connection.execute("PRAGMA page_size").fetchone()[0]
        finally:
            connection.close()
        return facts

    def snapshot(label: str, db_path: Path) -> None:
        time.sleep(0.5)
        with sample_lock:
            rss = process.memory_info().rss
            peak_rss["bytes"] = max(peak_rss["bytes"], rss)
        receipt["stages"].append({"label": label, "working_set_bytes": rss,
                                  "observed_peak_working_set_bytes": peak_rss["bytes"],
                                  **database_facts(db_path)})
        save()

    try:
        setup = seed(ROOT, FORK_PY, home, "B", [], data_path=empty_data)
        daemon_pid = daemon_for(home)
        if daemon_pid is None:
            raise RuntimeError("benchmark-owned daemon PID was not discoverable")
        process = psutil.Process(daemon_pid)
        executable = Path(process.exe()).resolve()
        command_line_owned = any(owner_marker in str(arg).casefold() for arg in process.cmdline())
        receipt["daemon"] = {
            "pid": daemon_pid,
            "executable_name": process.name(),
            "executable_path": str(executable),
            "expected_executable_path": str(expected_executable),
            "ownership_verified": command_line_owned and executable == expected_executable,
            "startup_ms_from_seed": setup.get("daemon_startup_ms"),
            "store_path": str(home / "memd" / "memories.db"),
        }
        save()
        if not receipt["daemon"]["ownership_verified"]:
            raise RuntimeError("daemon executable or isolated database ownership did not verify")
        os.environ["HERMES_HOME"] = str(home)
        os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
        os.environ["PATH"] = str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + os.environ.get("PATH", "")
        spec = importlib.util.spec_from_file_location(
            "hermes_memd_scaling", home / "plugins" / "hermes-memd" / "__init__.py",
            submodule_search_locations=[str(home / "plugins" / "hermes-memd")],
        )
        if spec is None or spec.loader is None:
            raise RuntimeError("isolated memd plugin could not be loaded")
        plugin = importlib.util.module_from_spec(spec)
        import sys
        sys.modules[spec.name] = plugin
        spec.loader.exec_module(plugin)
        provider_cls = importlib.import_module(f"{spec.name}.hermes_bridge").MemdMemoryProvider

        provider = provider_cls()
        started = time.perf_counter()
        provider.initialize("daemon-scaling", hermes_home=home, agent_context="primary")
        initialization_ms = (time.perf_counter() - started) * 1000
        process = psutil.Process(daemon_pid)
        executable = Path(process.exe()).resolve()
        command_line_owned = any(owner_marker in str(arg).casefold() for arg in process.cmdline())
        receipt["daemon"]["ready_reinitialize_ms"] = initialization_ms
        receipt["daemon"]["ownership_verified"] = command_line_owned and executable == expected_executable
        if not receipt["daemon"]["ownership_verified"]:
            raise RuntimeError("daemon executable or isolated database ownership did not verify")
        thread = threading.Thread(target=sampler, daemon=True)
        thread.start()
        db_path = home / "memd" / "memories.db"
        receipt["ingestion_method"] = (
            "MemdClient.store direct RPC to measure daemon storage/index scaling; "
            "bypasses MemdMemoryProvider RustMemoryStore whole-inventory compare_exchange writes"
        )
        MemdClient = importlib.import_module(f"{spec.name}.memory_client").MemdClient
        endpoint_options = importlib.import_module(f"{spec.name}.hermes_bridge").endpoint_options
        _, _, config, scope, _ = provider._binding("daemon-scaling")
        client = MemdClient(**endpoint_options(config["endpoint"]))
        snapshot("empty_database_after_startup", db_path)

        milestones = ((100, 7), (1000, 999), (10_000, 9999))
        previous = 0
        for size, fact_index in milestones:
            started = time.perf_counter()
            for index in range(previous, size):
                item = records[index]
                client.store({
                    "kind": "semantic",
                    "content": item["content"],
                    "tags": item["tags"],
                    "metadata": {"benchmark_id": item["id"]},
                    "namespace": scope["namespace"],
                    "access_scope": scope["access_scope"],
                    **({"agent_id": scope["agent_id"]} if scope.get("agent_id") else {}),
                })
            ingestion_ms = (time.perf_counter() - started) * 1000
            previous = size
            receipt["ingestion_batches"] = receipt.get("ingestion_batches", []) + [
                {"through_record_count": size, "batch_records": size - (0 if size == 100 else (100 if size == 1000 else 1000)),
                 "elapsed_ms": ingestion_ms}
            ]
            snapshot(f"after_{size}_records_before_retrieval", db_path)
            query = f"For project {fact_index:05d}, what is its stable code and deployment region?"
            retrieval_start = time.perf_counter()
            package = provider.recall(query, session_id="daemon-scaling", detail="normal",
                                      token_budget=1200, safe_available_tokens=1200)
            retrieval_ms = (time.perf_counter() - retrieval_start) * 1000
            receipt.setdefault("retrievals", []).append({
                "at_record_count": size,
                "elapsed_ms": retrieval_ms,
                "retrieved_count": package.retrieved_count,
                "selected_count": package.selected_count,
                "context_token_count": package.token_count,
                "token_count_method": package.token_count_method,
                "expected_fact_present_in_selected_context": str(100_000 + fact_index) in package.text
                    and f"region-{fact_index % 19:02d}" in package.text,
            })
            snapshot(f"after_{size}_records_after_retrieval", db_path)

        receipt["sampler"] = {"interval_ms": 50, "sample_count": sample_count["value"],
                               "peak_working_set_bytes": peak_rss["bytes"]}
        receipt["cleanup"] = {"attempted": True, "verified_pid": daemon_pid,
                               "verified_executable_path": str(executable)}
        stop.set()
        thread.join(timeout=2)
        process = psutil.Process(daemon_pid)
        if Path(process.exe()).resolve() != expected_executable or not any(
            owner_marker in str(arg).casefold() for arg in process.cmdline()
        ):
            receipt["cleanup"]["completed"] = False
            receipt["cleanup"]["reason"] = "ownership changed before cleanup"
        else:
            process.terminate()
            process.wait(timeout=15)
            receipt["cleanup"]["completed"] = True
        save()
    except Exception as exc:
        stop.set()
        if receipt.get("daemon"):
            receipt["daemon"]["measurement_failure_type"] = type(exc).__name__
        receipt["incomplete"] = True
        save()
        raise
    finally:
        stop.set()
        if daemon_pid is not None and not receipt.get("cleanup", {}).get("completed"):
            cleanup = receipt.setdefault("cleanup", {"attempted": True, "verified_pid": daemon_pid})
            try:
                owned = psutil.Process(daemon_pid)
                exe = Path(owned.exe()).resolve()
                if exe == expected_executable and any(owner_marker in str(arg).casefold() for arg in owned.cmdline()):
                    cleanup["verified_executable_path"] = str(exe)
                    owned.terminate()
                    owned.wait(timeout=15)
                    cleanup["completed"] = True
                else:
                    cleanup["completed"] = False
                    cleanup["reason"] = "isolated process ownership did not verify"
            except psutil.NoSuchProcess:
                cleanup["completed"] = True
                cleanup["reason"] = "process already exited"
            except (psutil.Error, psutil.TimeoutExpired) as exc:
                cleanup["completed"] = False
                cleanup["reason"] = type(exc).__name__
            save()
    print(result_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
