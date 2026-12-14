# Compact initial context: pre-change audit and baseline

## Audit captured before implementation changes

The graph MCP tools named by the repository instructions are not exposed in this session. This audit therefore uses direct source reads and targeted `rtk rg` searches.

### Existing lifecycle

- `agent/system_prompt.py::build_system_prompt_parts` assembles `stable`, `context`, and `volatile` tiers in that order. `_memory_parts()` is in the volatile tail, after skills and before plugin blocks, session/profile text, timestamps, and runtime hints.
- `_memory_parts()` adds built-in `MEMORY.md` and `USER.md`-backed data through `agent._memory_store.format_for_system_prompt()` when their config flags are enabled. This applies in the Rust mode too: `RustMemoryStore` implements the existing `MemoryStore` interface and exposes inventories through the old formatter.
- The current uncommitted experimental `memory.experimental_core_profile` path in `agent/agent_init.py` opts into `MemdMemoryProvider.build_core_profile()`. If available, it substitutes a profile block for the built-in blocks and suppresses the provider's additive system-prompt block. If provider setup is missing, it retains legacy injection. The profile is built during prompt assembly, so a rebuild can re-read and change it. It currently uses `core_profile.py`, not `ContextBuilder`, has a 300-token default, and is not persisted independently.
- `MemdMemoryProvider` binds the Rust daemon to the active profile namespace. `recall()` separately retrieves from both `namespace` and `namespace:user`, then delegates ranking, deduplication, formatting, and token-budget enforcement to `ContextBuilder`. Explicit `memd_memory` tool retrieval remains independent from system-prompt assembly.
- New agent initialization starts with no cached prompt. `conversation_loop.py::_restore_or_build_system_prompt` restores a session row's saved `system_prompt` when possible; otherwise it builds one and persists the full prompt to the session row. This is the existing resume mechanism, but there is no independently versioned initial-context snapshot or receipt.
- `agent/conversation_compression.py::_finish_compaction_boundary` handles both in-place compression and rotated compression. `_publish_rotated_compaction()` creates a new session id and calls `SessionDB.publish_compression_child()` with the compressed handoff and rebuilt prompt. In-place compression keeps the same id. Therefore only the rotated child is a confirmed lineage boundary; not every compression authorizes a new snapshot.
- Session lineage is represented by `sessions.parent_session_id` and compression end reasons, with chain traversal in `hermes_state_compression.py` / `hermes_state_sessions.py`. The child row receives the prompt during atomic publication. The DB has no compact-context-specific persistence.
- The outbound request is assembled from the cached system prompt in `agent/turn_request_assembly.py`; the system prompt is kept ahead of conversation history for prompt-prefix reuse. `agent/turn_usage.py::record_response_usage()` normalizes provider usage and records input, output, cache-read, and cache-write tokens to the session DB. Cached tokens are actual provider fields when supplied.

### Changes required

1. Make Rust compact-context mode explicit in config and suppress both built-in snapshot blocks and any external provider prompt block while preserving storage, flags, and tools.
2. Build the compact snapshot from Rust retrieval and `ContextBuilder` once per session id, then persist its text and receipt in a session-keyed DB record before prompt publication. Resume must load that record; failures must fail closed rather than regenerate over a conflicting lineage.
3. Place the immutable block at the end of the stable prompt tier, ahead of session-varying context. Rebuilds for the same lineage must reuse the persisted bytes.
4. Copy the exact snapshot to the compression child inside/alongside child publication only when the lineage rotates. In-place compaction keeps the existing snapshot. Ensure any existing compaction extraction/commit pipeline completes before refreshing the rotated child.
5. Keep `MemdMemoryProvider.recall()` and `ContextBuilder` dynamic retrieval unchanged and independently budgeted.
6. Add deterministic lifecycle and outbound-request tests, then rerun the same-provider/model synthetic workload. Existing historical measurements do not cover every requested metric, so missing fields must remain reported as unavailable rather than inferred.

## Baseline available before this change

The repository already contains a bounded live pilot in `benchmarks/core_profile_vs_on_demand/README.md` and raw receipts under `benchmarks/core_profile_vs_on_demand/results/raw/core-profile-20261118T052148Z-ddc158af/`. It used `openai-codex`, `gpt-6-luna`, Codex OAuth, and a synthetic 100-record fixture. Its B1 rows represent the prior Rust integration with the full native memory/profile injection; B2 is the current experimental compact-profile path. The run covered one self-contained and one implicit-recall task per configuration, not memory writes, compaction, lineage rotation, or resume.

| Metric | Previous B1 (self-contained / implicit recall) | Evidence type |
|---|---:|---|
| System-prompt tokens | unavailable | Not recorded in this pilot |
| Frozen memory/profile tokens | 2,327 rough tokens per task | Local rough estimate, not provider usage |
| Compact initial context tokens | n/a | B1 had no compact profile |
| Dynamic retrieval tokens | unavailable | Retrieval receipt reports latency/records, not token count |
| Total input tokens | 30,980 / 31,008 | Provider-reported |
| Cached input tokens | 15,232 / 0 | Provider-reported |
| Uncached input tokens | 15,748 / 31,008 | Derived as input minus cached |
| Output tokens | 49 / 42 | Provider-reported |
| LLM calls | 2 / 2 | Provider observer |
| Memory retrieval calls | 1 / 1 | Safe tool trace |
| Context-generation overhead | 0 additional model calls | Deterministic profile path; B1 had none |
| Total usage/cost | unavailable | No reliable price/billing record |

This is an existing historical baseline, not a complete controlled baseline for the requested lifecycle workload. In particular, the available artifacts cannot establish system-prompt token counts or compaction/resume behavior. The after-run report will preserve these gaps and identify any additional controlled measurements separately.
