# Phase 1 — Retrieval Decisions and Context Diagnostics

## Scope

This phase makes retrieval guidance freshness-aware, clarifies the compact snapshot, and improves per-question diagnostics. It does not change the Rust engine, snapshot selection algorithm, 800-token budget, scoring, or provider usage aggregation. No live provider calls were made during implementation validation; a separate follow-up benchmark was later run and is documented in `PHASE1_BENCHMARK_COMPARISON.md`.

## Changes

- `memd/clients/python/hermes_bridge.py` now tells the model to use a sufficient compact snapshot for stable facts and to retrieve when evidence is missing, incomplete, ambiguous, possibly stale, conflicting, or requires provenance/history. It explicitly says snapshots are frozen at lineage creation and to retrieve for latest or changed information. The guidance retains the existing self-contained/general-knowledge examples, implicit-reference handling, durable-write rules, and subagent read-only schema.
- `memd/clients/python/initial_context.py` labels the block as a compact, untrusted snapshot frozen at lineage creation, and labels the selected entries as known facts. The same complete serialized-block check enforces the caller’s existing budget; the configured 800-token limit was not raised.
- `memd/clients/python/context_builder.py` accepts an optional header. Dynamic retrieval keeps its existing default header; compact context uses a short local heading to avoid repeating it.
- `benchmarks/core_profile_vs_on_demand/memory_tool_trace.py` records opt-in run/question/architecture correlation, query presence/length and a run-scoped fingerprint, retrieved IDs/counts, result character count and local token estimate, snapshot hash/fact-presence, and instruction length/hash. Raw query text remains absent unless the synthetic fixture opt-in is passed. Existing non-benchmark trace rows retain their prior schema.
- `benchmarks/hermes_vs_memd/pilot_agent_worker.py` supplies the trace metadata, query arguments, snapshot receipt, and instruction hash, and measures the returned tool payload without saving its contents.
- `benchmarks/hermes_vs_memd/run_pilot_live.py` assigns each attempt a unique worker artifact directory, correlates memory calls with the provider call that requested them and the next call when present, and writes failure/result/receipt artifacts on worker exceptions without retaining exception messages. It preserves any partial per-call provider observation on those failure rows.
- `benchmarks/compact_initial_context/run_completion_benchmark.py` adds an explicit synthetic-query-text opt-in, passes run/question IDs, stores attempt artifact paths, and keeps its existing per-question checkpointing and usage aggregation.
- Focused tests cover snapshot budgeting/guidance, privacy and trace correlation: `tests/agent/test_compact_initial_context.py` and `tests/agent/test_benchmark_memory_trace.py`.

## Privacy and compatibility

Trace output does not include memory text or query text by default. The optional raw-query switch is only wired by the fixed synthetic completion fixture and only for architecture B. Fingerprints are scoped to the run so they can compare duplicates within one run without creating a cross-run query identifier. Local token estimates describe serialized tool-result size; provider usage receipts remain the authoritative token counts. Legacy sessions still use their persisted snapshot bytes, compact mode remains opt-in, and the non-memd tool schema is unchanged.

## Expected impact and limits

The instruction aims to prevent retrieval for self-contained questions and facts already supplied by the snapshot while preserving retrieval for freshness, uncertainty, conflict, and provenance. It should reduce avoidable tool-request/continuation cycles if the model follows the guidance; the amount cannot be established offline because the direct-answer counterfactual has no provider receipt. The new trace will show, for each actual memory-tool request, the associated request-call usage and whether a following provider call occurred. Result size and query fingerprints help rank further compression or deduplication work, but this phase does not change result ranking, top-k, retrieval caching, prompt assembly, or model-call semantics.

Risks: the compact snapshot can be stale by design, so the explicit freshness triggers must remain. Tool instructions cannot guarantee model behavior. A result fingerprint is not a substitute for invalidation if future query-result caching is introduced. The next benchmark must check correctness and freshness-sensitive cases alongside tokens.

## Validation

- Focused offline tests passed (47): compact-context guidance and budget, run-scoped query fingerprints, text redaction, request/continuation usage correlation, unique retained worker artifacts on failure, Rust lineage integration, benchmark fixture contracts, and subagent read-only behavior.
- Implementation-validation tests made no live provider calls. The later benchmark run is recorded separately; original raw results were preserved and `completion-benchmark-latest.json` was restored byte-for-byte.
- `scripts/run_tests.sh` could not start in this Windows checkout because its activation step encounters CRLF line endings in `activate`; the same isolated fork Python ran the focused pytest files directly with its temporary directory inside the workspace.
- `ruff format --check` over all touched files reports pre-existing formatting drift across nine large files. To avoid unrelated whole-file rewrites, only the new trace test file was formatted and verified with Ruff. Changed Python files passed `py_compile`, and `git diff --check` passed.

## Follow-up benchmark run

The paired runner was executed on all 30 questions using `openai-codex` / `gpt-6-luna` and the unchanged `model_recall_dataset.json`. The Phase 1 result and baseline comparison are in `PHASE1_BENCHMARK_COMPARISON.md`. It completed 29 of 30 memd answers; D-03 timed out with no provider usage receipt. The resume boundary also created a new correction-conflict lineage for D-05, so that row is not a strict same-lineage comparison. The existing scored-v3 baseline and raw latest result were preserved; no raw-query opt-in was used. The run confirms four known snapshot facts were answered without retrieval, but aggregate memd provider tokens were 3.4% higher than baseline.
