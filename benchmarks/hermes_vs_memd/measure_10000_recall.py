"""One bounded token-free recall probe against the completed 10,000-record daemon DB."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import psutil

from pilot_prepare import FORK_PY, HERE, MEMD, ROOT
from run_pilot_live import daemon_for


def main() -> int:
    home = HERE / "results" / "raw" / "daemon-scaling-20261118T025324Z-14d09d41" / "profile-B"
    out = home.parent / "recall-10000-followup-verified.json"
    os.environ["HERMES_HOME"] = str(home)
    os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
    os.environ["PATH"] = str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + os.environ.get("PATH", "")
    plugin_dir = home / "plugins" / "hermes-memd"
    spec = importlib.util.spec_from_file_location(
        "hermes_memd_recall_probe", plugin_dir / "__init__.py",
        submodule_search_locations=[str(plugin_dir)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("isolated memd plugin could not be loaded")
    plugin = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = plugin
    spec.loader.exec_module(plugin)
    bridge = importlib.import_module(f"{spec.name}.hermes_bridge")
    client_module = importlib.import_module(f"{spec.name}.memory_client")
    builder_module = importlib.import_module(f"{spec.name}.context_builder")
    provider = bridge.MemdMemoryProvider()
    started = time.perf_counter()
    provider.initialize("recall-10000", hermes_home=home, agent_context="primary")
    startup_ms = (time.perf_counter() - started) * 1000
    pid = daemon_for(home)
    if pid is None:
        raise RuntimeError("isolated daemon PID was not found")
    process = psutil.Process(pid)
    executable = Path(process.exe()).resolve()
    expected_executable = MEMD.resolve()
    owner_marker = str((home / "memd" / "memories.db").resolve()).casefold()
    owns_store = any(owner_marker in str(arg).casefold() for arg in process.cmdline())
    receipt = {
        "profile": str(home),
        "database_record_count": None,
        "daemon_pid": pid,
        "daemon_executable_path": str(executable),
        "ownership_verified": executable == expected_executable and owns_store,
        "startup_ms": startup_ms,
        "provider_calls": 0,
        "client_timeout_seconds": 120,
    }
    try:
        if not receipt["ownership_verified"]:
            raise RuntimeError("daemon ownership verification failed")
        db_path = home / "memd" / "memories.db"
        import sqlite3
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        receipt["database_record_count"] = connection.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        connection.close()
        rss_before = process.memory_info().rss
        _, _, config, scope, _ = provider._binding("recall-10000")
        endpoint = bridge.endpoint_options(config["endpoint"])
        client = client_module.MemdClient(**endpoint, timeout=120)
        query = "For project 09999, what is its stable code and deployment region?"
        started = time.perf_counter()
        main_hits = client.retrieve(query, k=min(int(config.get("top_k", 10)), 100), scope=scope, mode="hybrid")
        user_hits = client.retrieve(query, k=min(int(config.get("top_k", 10)), 100),
                                    scope={**scope, "namespace": scope["namespace"] + ":user"}, mode="hybrid")
        retrieval_ms = (time.perf_counter() - started) * 1000
        budget, reason = bridge._resolve_budget("normal", config, 1200, 1200, None)
        builder = builder_module.ContextBuilder(
            minimum_utility_per_token=float(config.get("minimum_utility_per_token", 0.0)))
        format_started = time.perf_counter()
        package = builder.build(main_hits + user_hits, token_budget=budget, detail="normal", budget_reason=reason)
        formatting_ms = (time.perf_counter() - format_started) * 1000
        rss_after = process.memory_info().rss
        receipt.update({
            "retrieval_succeeded": True,
            "retrieval_ms": retrieval_ms,
            "context_formatting_ms": formatting_ms,
            "retrieved_count": package.retrieved_count,
            "selected_count": package.selected_count,
            "context_tokens_rough": package.token_count,
            "expected_fact_in_selected_context": "109999" in package.text and "region-05" in package.text,
            "working_set_before_retrieval_bytes": rss_before,
            "working_set_after_retrieval_bytes": rss_after,
        })
        client.close()
    except Exception as exc:
        receipt["retrieval_succeeded"] = False
        receipt["failure_type"] = type(exc).__name__
        receipt["working_set_at_failure_bytes"] = process.memory_info().rss
    finally:
        try:
            process = psutil.Process(pid)
            still_owned = Path(process.exe()).resolve() == expected_executable and any(
                owner_marker in str(arg).casefold() for arg in process.cmdline()
            )
            if still_owned:
                process.terminate()
                process.wait(timeout=15)
                receipt["cleanup_completed"] = True
            else:
                receipt["cleanup_completed"] = False
        except psutil.NoSuchProcess:
            receipt["cleanup_completed"] = True
    out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
