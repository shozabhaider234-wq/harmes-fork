# Rust Memory Learning Across Hermes Lineages: E2E Verification

**Result: PASS for the real Rust persistence and Hermes lineage lifecycle.** This run used the release `memd` daemon, `MemCoreEngine`, SQLite, and the real MiniLM ONNX model. It used Hermes' deterministic local compaction-summary fallback and did not call a hosted model. Provider-reported usage and model-answer quality are therefore unavailable.

## Architecture paths inspected

The test exercises the current implementation at these boundaries:

| Concern | Implementation path |
|---|---|
| Compact snapshot generation and frozen per-lineage state | `agent/compact_initial_context.py`, `memd/clients/python/initial_context.py` |
| Rust provider and retrieval/write bridge | `memd/clients/python/hermes_bridge.py`, `memd/clients/python/context_builder.py`, `memd/clients/python/native_store.py` |
| Compaction-time deterministic candidate extraction and receipt | `agent/compaction_memory_extraction.py` |
| Actual Hermes compression and child-lineage rotation | `agent/conversation_compression.py::_commit_compaction()` and `_publish_rotated_compaction()` |
| Session snapshot, receipt and child persistence | `hermes_state_sessions.py` and the `SessionDB` facade |
| Stable prompt assembly and legacy block exclusion | `agent/system_prompt.py` |
| Final API message assembly | `agent/turn_request_assembly.py::build_api_messages()` |
| Persistent production Rust engine | `memd/crates/memd/src/main.rs` and the Rust storage/engine modules |

The observed rotation order is:

```text
Hermes _compress_context
  → commit_memory_session
  → durable candidate extraction and Rust write acknowledgement
  → child publication attempt
  → published child lineage
  → build child system prompt / generate child compact context
```

The first publication was deliberately failed after the Rust write. Retrying the same compaction reused the extraction receipt, did not write a duplicate, then published one child and generated its context. This exercises the real compaction orchestration; the deterministic compressor fallback avoids any external model dependency. In-place compaction retains the existing lineage and snapshot; child snapshot generation is attached to successful child publication.

## Test configuration and reproducibility

- Provider/model configuration in the test agent: `hermes-memd` / `test/model` (the model value is inert; no model request is made).
- Rust daemon: repository release binary `memd/target-gnu/release/memd.exe`, TCP transport on an ephemeral loopback port.
- Backend: production `MemCoreEngine` with persistent SQLite and real `all-MiniLM-L6-v2` ONNX embeddings. The daemon command has no `--mock` or synthetic-backend option.
- Isolated store: a fresh pytest temporary directory, separate from user data. The artifact records the exact temporary database path for the run; pytest removes its temporary directory after completion.
- Memory namespace: profile-derived `lineage-e2e:<profile identity>`, with assertions that a second profile namespace and a separate user namespace are empty.
- Session store: a temporary `HERMES_HOME` and isolated `SessionDB` SQLite file.
- Context budget: 800 tokens per snapshot.
- Token counter: deterministic fixture counter `(serialized_text_length + 3) // 4`. Snapshot diagnostics call this `caller_supplied`; it is a local approximate count, not an active-model tokenizer result.
- Compaction summary: Hermes `ContextCompressor` deterministic local fallback. No external model call is counted or implied.

Exact command used on this Windows checkout:

```powershell
rtk powershell -NoProfile -Command "& 'C:\Program Files\Git\bin\bash.exe' -c 'export HERMES_PYTHON=/e/AI_Project_Sem3/harmes-fork/benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe; scripts/run_tests.sh tests/agent/test_compact_initial_context_rust_e2e.py -x -v --tb=short'"
```

Focused regression command:

```powershell
rtk powershell -NoProfile -Command "& 'C:\Program Files\Git\bin\bash.exe' -c 'export HERMES_PYTHON=/e/AI_Project_Sem3/harmes-fork/benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe; scripts/run_tests.sh tests/agent/test_compact_initial_context.py tests/hermes_state/test_compression_lineage_guard.py -x'"
```

Raw machine-readable measurements are in [`results/rust-lineage-e2e-latest.json`](results/rust-lineage-e2e-latest.json). The exact database path there is ephemeral and is not a reusable user database.

## Lifecycle results

| Check | Result and evidence |
|---|---|
| Start and connect to Rust daemon | **PASS — real Rust.** Daemon ping succeeds over its TCP transport; memory starts empty in the isolated namespace. |
| Lineage A snapshot | **PASS — real Rust + Hermes.** Session `lineage-A`; hash `3c179fe74b9670ad2f91ef7411d0b0d9548c4a567cae06cfde63c931b3145fda`; 38 estimated tokens / 800; zero selected memories; not truncated; budget respected. |
| Legacy prompt layers | **PASS — final request assembly inspected.** Sentinel MEMORY and USER snapshot blocks are absent from both lineages' system content. Compact context appears exactly once and stays byte-identical across two assembled calls per lineage. Dynamic evidence remains in a separate user message. |
| New Lineage A fact | **PASS.** The exact test decision was present in the conversation, absent from Rust before extraction, absent from A's prompt, and A's snapshot hash stayed unchanged after the decision and memory write. |
| Extraction and Rust persistence | **PASS — real Rust.** One candidate stored, zero duplicates, zero rejected, zero model calls, using `explicit_user_statement_rules_v1`. Rust acknowledged the write before child context generation. The stored record has Lineage A session/provenance metadata and a source reference. |
| Retry after child publication failure | **PASS.** The first real publication attempt was injected to fail after extraction. Retry reused the completed receipt; inventory still contained exactly one decision and only one child lineage was successfully published. |
| Lineage B snapshot | **PASS — real Rust + Hermes.** Child lineage `20261120_052815_bce4bd`; hash `cd875d9b48f8c88151bb7b6e46a6508aa783d6f89c8733aacd82d497bef86a50`; one selected memory ID `mem_9382cb8fb2cf46619ede8852190ca707`; 116 estimated tokens / 800; budget respected. |
| Snapshot selection diagnostic | `truncated=true` for B means the retrieval candidate set was reduced (3 retrieved, 1 selected); it does **not** mean the serialized context exceeded the budget or was cut mid-structure. `budget_respected=true` and 116 ≤ 800. |
| Namespace isolation | **PASS — real Rust.** Decision is in the session's private profile namespace; the other profile namespace and separate user namespace remain empty. |
| Resume and daemon restart | **PASS — real Rust + Hermes.** Session DB and daemon were closed/restarted against the same isolated SQLite file. B resumes with the same lineage, snapshot text/hash, compaction-summary message, and no regeneration or duplicate write. The decision remains directly retrievable after restart. |
| Daemon unavailable during extraction | **PASS — failure is observable.** Extractor records `incomplete`, zero stored, and the connection error. Recovery reuses that stable incomplete receipt; it does not report success or mutate committed snapshots. |
| Dynamic retrieval | **PASS — real Rust.** Three post-restart `MemdMemoryProvider.recall()` calls return the decision within the configured 300-token retrieval budget, separately from the initial system context. |
| Final message construction | **PASS — Hermes message assembly.** `build_api_messages()` output was checked for two calls per lineage. No provider adapter/network request was sent. |

The extraction metadata schema mismatch found by this test was fixed: Rust record metadata accepts string values, so `conflicts_with` is now stored as compact JSON text rather than a Python list. The successful persistent write and subsequent retrieval verify the corrected path.

## Snapshot and usage measurements

| Metric | Lineage A | Lineage B |
|---|---:|---:|
| Compact context tokens (local estimate) | 38 | 116 |
| Configured budget / respected | 800 / yes | 800 / yes |
| Selected memory count | 0 | 1 |
| Snapshot generation | 81.17 ms | 88.33 ms |
| Full system-prompt tokens (char/4 estimate) | 2,826 | 2,904 |
| Final message assemblies inspected | 2 | 2 |
| Provider-reported input/cached/output tokens | unavailable | unavailable |

Additional local measurements from this run:

- Rust retrieval: 19 samples across initial-context formation and dynamic recall; median **11.56 ms**, p95 **24.65 ms**.
- Acknowledged Rust write: **71.43 ms** (one write sample).
- Deterministic extraction: **75.85 ms**, 12,000-character bounded input, one stored candidate, zero model calls, zero extraction output tokens.
- Dynamic recall: 3 measured calls; median **15.06 ms**.
- Resume/prompt restoration: **42.32 ms**.
- Rust daemon RSS after restart: **144,416,768 bytes**.
- Model calls: **0**. Provider-reported tokens and cost: **unavailable**, not zero usage from a provider.

All context/system-prompt token values above are local estimates. This E2E uses the caller-supplied fixture counter for the serialized snapshot and characters divided by four for the full prompt. It does not claim model-tokenizer accuracy, cache hits, billing, or cost reduction.

## Test results and historical comparison

- **PASS — real Rust and actual Hermes compaction/lineage orchestration:** `tests/agent/test_compact_initial_context_rust_e2e.py` — 1 passed, 0 failed (latest run 34.5 seconds).
- **PASS — focused unit/lineage regressions:** `tests/agent/test_compact_initial_context.py` and `tests/hermes_state/test_compression_lineage_guard.py` — 31 passed, 0 failed.
- **Historical pilot only:** [`REPORT.md`](REPORT.md) records the prior matched two-task `openai-codex` / `gpt-6-luna` / Codex OAuth comparison: reported input 62,980 → 59,288 (5.86% lower) and estimated system prompt 31,190 → 27,646. That earlier pilot did not exercise this compaction/extraction lifecycle and is not a measurement from this E2E run. Its historical-recall question was answered incorrectly by both variants.

## Recall quality and limitations

The deterministic checks establish that the fact is in Lineage B's compact context and that Rust dynamic retrieval returns the exact stored fact with provenance under budget. This is evidence availability, **not** a model answer-quality result: no model was called. The historical pilot's failed recall remains unresolved as a reasoning-quality issue; this E2E cannot show an improvement or regression in model reasoning.

This run is a single synthetic decision and one child lineage, not a multi-task provider benchmark. It does not measure a provider cache hit, real model tokens, output usage, or billed cost. The offline-daemon failure is tested during extraction; the daemon is restored before context B generation. Retrying that same compaction runs its incomplete record again, and exact dedupe keeps writes idempotent; a committed compaction whose extraction failed is not retried later. The compressor's deterministic fallback verifies Hermes' real boundary and lineage publication but does not assess model-generated summary quality.

The existing architecture audit and historical baseline remain in [`audit-and-baseline.md`](audit-and-baseline.md); this report adds the real Rust/Hermes integration evidence without rewriting that baseline.
