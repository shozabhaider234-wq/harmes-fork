"""Seed only the fresh benchmark profiles through their native memory APIs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import importlib.util
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--system", choices=("A", "B"), required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    os.environ["HERMES_HOME"] = str(args.home)
    os.environ["HERMES_RUNTIME_DIR"] = str(args.home / "runtime")
    sys.path.insert(0, str(args.source_root))
    records = [json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines()]

    if args.system == "A":
        from tools.memory_tool_store import MemoryStore
        store = MemoryStore(memory_char_limit=200_000)
        store.load_from_disk()
        failed = []
        for record in records:
            result = store.add("user" if record.get("target") == "user" else "memory", record["content"])
            if not result.get("success"):
                failed.append({"id": record.get("id"), "error": result.get("error", "native memory write failed")})
        if failed:
            raise RuntimeError(f"native memory writes failed: {failed!r}")
        persisted = set(store.memory_entries) | set(store.user_entries)
        missing = [record["id"] for record in records if record["content"] not in persisted]
        if missing:
            raise RuntimeError(f"native memory fixture did not persist all requested facts: {missing!r}")
        print(json.dumps({"system": "A", "seeded": len(store.memory_entries) + len(store.user_entries),
                          "storage": "native MEMORY.md / USER.md", "provider_calls": 0,
                          "coverage_verified": True,
                          "fixture_content_sha256": __import__("hashlib").sha256(
                              "\n".join(sorted(record["content"] for record in records)).encode("utf-8")
                          ).hexdigest()}))
        return 0

    plugin_dir = args.home / "plugins" / "hermes-memd"
    spec = importlib.util.spec_from_file_location(
        "hermes_memd_benchmark", plugin_dir / "__init__.py",
        submodule_search_locations=[str(plugin_dir)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    from hermes_memd_benchmark.hermes_bridge import MemdMemoryProvider

    provider = MemdMemoryProvider()
    daemon_started = time.perf_counter()
    provider.initialize("benchmark-seed", hermes_home=args.home, agent_context="primary")
    daemon_startup_ms = (time.perf_counter() - daemon_started) * 1000
    for record in records:
        provider.ingest_memory({"content": record["content"], "kind": record["kind"],
                                "category": record.get("category", "fact"),
                                "importance": record.get("importance", 0.5),
                                "confidence": record.get("confidence", 1.0),
                                "expires_at": record.get("expires_at"),
                                "tags": record["tags"], "metadata": {"benchmark_id": record["id"]}},
                               session_id=record["session_id"], target=record.get("target", "memory"))
    inventory = provider.memory_inventory()
    persisted = {str(row.get("content", "")) for row in inventory}
    missing = [record["id"] for record in records if record["content"] not in persisted]
    if missing:
        raise RuntimeError(f"Rust memory fixture did not persist all requested facts: {missing!r}")
    print(json.dumps({"system": "B", "seeded": len(records),
                      "storage": str(args.home / "memd" / "memories.db"), "provider_calls": 0,
                      "daemon": "provider-managed Rust memd", "daemon_startup_ms": daemon_startup_ms,
                      "credentials_copied": False, "coverage_verified": True,
                      "fixture_content_sha256": __import__("hashlib").sha256(
                          "\n".join(sorted(record["content"] for record in records)).encode("utf-8")
                      ).hexdigest()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
