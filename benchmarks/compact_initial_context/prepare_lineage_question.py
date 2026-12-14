"""Create a real Hermes compression child from one synthetic durable decision."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("A", "B"), required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--decision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--parent-session-id")
    parser.add_argument("--snapshot-presentation",
                        choices=("production", "json", "plain", "compact_readable", "compact_readable_sources"),
                        default="production")
    parser.add_argument("--snapshot-token-budget", type=int, default=800)
    parser.add_argument("--single-tool", action="store_true")
    parser.add_argument("--retrieval-guidance-variant", choices=("control", "clarified", "complete", "short", "noverify"))
    parser.add_argument("--memory-action-guidance-variant", choices=("control", "clarified"))
    args = parser.parse_args()
    os.environ["HERMES_HOME"] = str(args.home)
    os.environ["HERMES_RUNTIME_DIR"] = str(args.home / "runtime")
    sys.path.insert(0, str(args.source_root))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from pm import environments as pm_environments
    pm_environments.dependency_home_root = lambda: args.home / ".benchmark-pm-state"

    from hermes_state import SessionDB
    from run_agent import AIAgent
    from tools.memory_tool_store import MemoryStore

    session_db = SessionDB(db_path=args.home / "state.db")
    parent_id = args.parent_session_id or f"eval-parent-{time.time_ns()}"
    agent = AIAgent(
        api_key="benchmark-no-request", base_url="https://invalid.example/v1",
        provider="openai-codex", model="gpt-6-luna", quiet_mode=True,
        session_db=session_db, session_id=parent_id, skip_context_files=True, skip_memory=True,
    )
    agent._memory_enabled = True
    agent._user_profile_enabled = True
    memory_store = MemoryStore(memory_char_limit=200_000)
    memory_store.load_from_disk()
    agent._memory_store = memory_store
    events = []
    provider = None
    manager = None
    if args.architecture == "B":
        plugin_dir = args.home / "plugins" / "hermes-memd"
        spec = importlib.util.spec_from_file_location(
            "hermes_memd_lineage_eval", plugin_dir / "__init__.py",
            submodule_search_locations=[str(plugin_dir)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        bridge = importlib.import_module(f"{spec.name}.hermes_bridge")
        MemdMemoryProvider = bridge.MemdMemoryProvider
        provider = MemdMemoryProvider()
        provider.initialize(parent_id, hermes_home=args.home, agent_context="primary")
        if args.retrieval_guidance_variant or args.memory_action_guidance_variant:
            # Compaction saves the session's tool list, and the resumed worker sends those bytes.
            from benchmarks.compact_initial_context.retrieval_guidance import benchmark_memd_schemas
            live_schemas = provider.get_tool_schemas
            provider.get_tool_schemas = lambda: benchmark_memd_schemas(
                live_schemas(), args.retrieval_guidance_variant or "control",
                args.memory_action_guidance_variant)
        from agent.memory_manager import MemoryManager
        manager = MemoryManager()
        manager.add_provider(provider)
        agent._memory_manager = manager
        agent._compact_initial_context_requested = True
        agent._compact_initial_context_extract_on_compaction = True
        agent._initial_context_token_budget = args.snapshot_token_budget
        agent._initial_context_allow_create = True
        if args.single_tool:
            from agent.memory_manager import inject_memory_provider_tools
            agent._compact_initial_context_single_tool = True
            inject_memory_provider_tools(agent)

        original_ingest = provider.ingest_memory
        def timed_ingest(*call_args, **kwargs):
            memory_id = original_ingest(*call_args, **kwargs)
            events.append({"event": "rust_write_ack", "memory_id": memory_id,
                           "time": time.perf_counter()})
            return memory_id
        provider.ingest_memory = timed_ingest
        original_build = provider.build_initial_context
        def timed_build(**kwargs):
            if args.snapshot_presentation != "production":
                kwargs["presentation"] = args.snapshot_presentation
            events.append({"event": "context_generation_start", "session_id": agent.session_id,
                           "time": time.perf_counter()})
            value = original_build(**kwargs)
            events.append({"event": "context_generation_complete", "session_id": agent.session_id,
                           "time": time.perf_counter()})
            return value
        provider.build_initial_context = timed_build

    agent._initial_context_allow_create = True
    session_db.create_session(parent_id, "cli", model="gpt-6-luna")
    initial_prompt = agent._build_system_prompt("")
    agent._cached_system_prompt = initial_prompt
    parent_snapshot = session_db.get_initial_context_snapshot(parent_id)

    legacy_memory_write_ack = None
    if args.architecture == "A":
        write = memory_store.add("memory", args.decision)
        if not write.get("success") or args.decision not in memory_store.memory_entries:
            raise RuntimeError(f"legacy durable memory write failed: {write!r}")
        legacy_memory_write_ack = True

    messages = []
    for index in range(10):
        user_text = args.decision if index == 4 else f"User request {index}: continue the project plan."
        user_text += "\n" + (f"user-detail-{index} " * 180)
        assistant_text = f"Completed project action {index}; preserve confirmed decisions.\n"
        assistant_text += f"assistant-detail-{index} " * 220
        messages.extend([{"role": "user", "content": user_text},
                         {"role": "assistant", "content": assistant_text}])
    messages.append({"role": "user", "content": "Continue with the next implementation step."})
    # Answered here: left open, Hermes joins it to the benchmark question and the model works on both.
    messages.append({"role": "assistant", "content": "The next implementation step is complete."})
    session_db.append_message(parent_id, "user", args.decision)
    session_db.append_message(parent_id, "assistant", messages[1]["content"])
    session_db.append_message(parent_id, "user", messages[2]["content"])

    compressor = agent.context_compressor
    compressor._compression_feasibility_checked = True
    compressor._feasibility_skip = lambda *_a, **_kw: True
    agent.compression_in_place = False
    compaction_id = f"compression:{parent_id}:{session_db.get_active_message_watermark(parent_id)}"
    started = time.perf_counter()
    compacted, _ = agent._compress_context(
        messages, "", approx_tokens=100_000, task_id="completion-cross-lineage", force=False)
    if agent.session_id == parent_id:
        compacted, _ = agent._compress_context(
            messages, "", approx_tokens=100_000, task_id="completion-cross-lineage", force=True)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    child_id = agent.session_id
    child_snapshot = session_db.get_initial_context_snapshot(child_id)
    summary = "\n".join(str(message.get("content", "")) for message in (compacted or [])
                         if isinstance(message, dict))
    extraction = session_db.get_compaction_memory_extraction(compaction_id) if args.architecture == "B" else None
    result = {
        "architecture": args.architecture, "parent_session_id": parent_id,
        "snapshot_presentation_variant": args.snapshot_presentation,
        "child_session_id": child_id if child_id != parent_id else None,
        "lineage_rotated": child_id != parent_id, "parent_snapshot": parent_snapshot,
        "child_snapshot": child_snapshot, "summary_contains_decision": args.decision in summary,
        "compaction_summary": summary, "compacted_message_count": len(compacted or []),
        "extraction_receipt": extraction, "events": events,
        "legacy_memory_write_ack": legacy_memory_write_ack,
        "write_precedes_child_context": (
            bool(events) and any(event["event"] == "rust_write_ack" for event in events)
            and any(event["event"] == "context_generation_start" and event.get("session_id") != parent_id
                    for event in events)
            and max(event["time"] for event in events if event["event"] == "rust_write_ack")
            < min(event["time"] for event in events if event["event"] == "context_generation_start"
                  and event.get("session_id") != parent_id)
        ) if args.architecture == "B" else None,
        "decision_sha256": hashlib.sha256(args.decision.encode("utf-8")).hexdigest(),
        "compaction_elapsed_ms": elapsed_ms,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    if manager:
        manager.shutdown_all()
    session_db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
