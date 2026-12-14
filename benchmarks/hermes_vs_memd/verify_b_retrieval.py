"""Token-free retrieval verification for the isolated 100-record B pilot."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import time
from pathlib import Path


def _load_provider(home: Path):
    plugin_dir = home / "plugins" / "hermes-memd"
    spec = importlib.util.spec_from_file_location(
        "hermes_memd_verify", plugin_dir / "__init__.py",
        submodule_search_locations=[str(plugin_dir)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("provider_import_failed")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    from hermes_memd_verify.hermes_bridge import MemdMemoryProvider
    return MemdMemoryProvider


def _contains_source(hits: list[dict], source_id: str) -> bool:
    for hit in hits:
        entry = hit.get("entry") if isinstance(hit.get("entry"), dict) else {}
        metadata = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        nested = entry.get("entry") if isinstance(entry.get("entry"), dict) else entry
        metadata = metadata or (nested.get("metadata") if isinstance(nested.get("metadata"), dict) else {})
        if metadata.get("benchmark_id") == source_id:
            return True
    return False


def _failure(exc: BaseException, stage: str) -> dict:
    frames = []
    tb = exc.__traceback__
    while tb:
        frame = tb.tb_frame
        frames.append({"file": Path(frame.f_code.co_filename).name,
                       "line": tb.tb_lineno, "function": frame.f_code.co_name})
        tb = tb.tb_next
    return {"failure_stage": stage, "exception_class": type(exc).__name__,
            "error_code": str(exc) if str(exc).isascii() and len(str(exc)) < 100 else "sanitized",
            "traceback": frames}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    args = parser.parse_args()
    home = args.home.resolve()
    args.result.parent.mkdir(parents=True, exist_ok=True)
    result: dict = {"schema": 1, "mode": "token_free", "expected_record_count": 100,
                    "stages_reached": [], "worker_exit_status": None}
    stage = "configuration"
    try:
        os.environ["HERMES_HOME"] = str(home)
        os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
        sys.path.insert(0, str(args.source_root.resolve()))
        config = json.loads((home / "memd.json").read_text(encoding="utf-8-sig"))
        database = (home / "memd" / "memories.db").resolve()
        key = os.path.normcase(str(home))
        expected_namespace = str(config.get("namespace", "hermes")) + ":" + hashlib.sha256(key.encode()).hexdigest()
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
            rows = db.execute(
                "SELECT namespace, access_scope, COALESCE(agent_id, ''), COUNT(*) "
                "FROM memories GROUP BY namespace, access_scope, COALESCE(agent_id, '')"
            ).fetchall()
            result.update({
                "database_exists": database.is_file(),
                "configured_store_matches_seeded_database": Path(config.get("store_path", "")).resolve() == database,
                "record_count": sum(row[3] for row in rows),
                "namespace_scope_groups_match_profile": all(row[0] == expected_namespace and row[1] == "private" and row[2] == "" for row in rows),
                "namespace_scope_group_count": len(rows),
            })
        result["stages_reached"].append("configuration")

        stage = "provider_initialization_and_daemon_connection"
        Provider = _load_provider(home)
        provider = Provider()
        provider.initialize("benchmark-token-free", hermes_home=home, agent_context="primary")
        _, _, cfg, scope, _ = provider._binding()
        result["daemon_connected"] = True
        result["configured_endpoint_scheme"] = str(cfg["endpoint"]).partition(":")[0]
        result["scope_matches_seeded_profile"] = scope["namespace"] == expected_namespace and scope["access_scope"] == "private" and not scope.get("agent_id")
        result["stages_reached"].append("daemon_connection")

        from hermes_memd_verify.memory_client import MemdClient
        from hermes_memd_verify.hermes_bridge import endpoint_options
        exact_query = "What are the Borealis fixture stable code and deployment zone?"
        semantic_query = "For the quiet-hours mobile release, what maximum devices are permitted in one notification wave?"
        direct = {}
        for name, query, source_id in (
            ("exact", exact_query, "pilot-exact"),
            ("semantic", semantic_query, "pilot-semantic"),
        ):
            started = time.perf_counter()
            with MemdClient(**endpoint_options(cfg["endpoint"])) as client:
                hits = client.retrieve(query, k=10, scope=scope, mode="hybrid")
            direct[name] = {"retrieved_count": len(hits), "expected_source_retrieved": _contains_source(hits, source_id),
                            "latency_ms": (time.perf_counter() - started) * 1000}
        result["direct_daemon"] = direct
        result["stages_reached"].append("direct_exact_and_semantic_retrieval")

        stage = "provider_retrieval"
        for name, query, expected_answer in (
            ("exact", exact_query, "731904"),
            ("semantic", semantic_query, "17 devices per wave"),
        ):
            started = time.perf_counter()
            package = provider.recall(query, token_budget=1200, safe_available_tokens=1200,
                                      context_capacity=1200)
            elapsed = (time.perf_counter() - started) * 1000
            result.setdefault("provider", {})[name] = {
                "retrieved_count": package.retrieved_count,
                "selected_count": package.selected_count,
                "expected_answer_present_in_context": expected_answer.casefold() in package.text.casefold(),
                "context_token_estimate": package.token_count,
                "latency_ms": elapsed,
            }
        result["stages_reached"].append("provider_retrieval_and_context_build")
        result["worker_exit_status"] = 0
    except BaseException as exc:
        result.update(_failure(exc, stage))
        result["worker_exit_status"] = 1
    finally:
        args.result.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return int(result["worker_exit_status"])


if __name__ == "__main__":
    raise SystemExit(main())
