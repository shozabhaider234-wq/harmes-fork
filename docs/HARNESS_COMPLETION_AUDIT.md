# Harness completion audit

Audit began 2026-11-25 from checkout `5a4880a14d` on branch
`codex/b2-memory-subagent`. The Prime, learning-provider, task-harness and
documentation rows were corrected 2026-11-28 against `4101bb0a83` (Prime runtime wiring
landed in `63218af3a9`) plus the HER-15 wiring fixes on `fix/review-issues`. The checkout
has extensive uncommitted user work; it is
preserved. The MCP code graph was unavailable in this session, so code references
were found with repository search and checked in source. This is an implementation
status audit, not a fresh test receipt.

## Scope adjustment

Memory benchmarks, quality metrics (including Recall@k/MRR), storage and retrieval
performance, RAM/token comparisons, core-profile comparisons, scalability experiments,
and memory ablations are deferred by the user's updated scope. Existing benchmark
scripts, result directories, and reports are preserved and were not run or extended.
Controlled deterministic fixtures remain in scope for correctness and Prime candidate
accept/reject decisions.

## Status by subsystem

| Subsystem | Audit classification | Evidence and remaining work |
|---|---|---|
| Rust memory engine and daemon | Implemented; previously tested on Windows GNU | SQLite/FTS/vector storage, protocol, migrations, daemon and Python client coverage are described in [memd/VALIDATION.md](../memd/VALIDATION.md). The recorded suites are historical; this task has not rerun the Rust workspace. MSVC and native Unix certification remain unavailable in the recorded environment. |
| Hermes memory integration | Implemented; partially integration-tested | The opt-in provider and native background-review routing are described in [memd/INTEGRATION.md](../memd/INTEGRATION.md) and [memd/NATIVE_REVIEW.md](../memd/NATIVE_REVIEW.md). A new-session live persistence pass is not part of this audit. |
| Persistent memory across restarts | Implemented; unit/integration evidence exists | Rust SQLite persistence and daemon restart checks are recorded in `memd/VALIDATION.md`; real normal-session restart evidence should be refreshed after the current working-tree changes. |
| Memory isolation and parent-child access | Implemented; partially verified | Profile hashing, namespace filtering, and child read-only routing have source/tests in `memd/clients/python/hermes_bridge.py`, `tests/tools/test_delegate_memd_access.py`, and `tests/tools/test_memd_subagent_readonly.py`. The recorded live run is synchronous and documents a cleanup failure plus unverified asynchronous delivery in `memd/PARENT_CHILD_E2E_RESULT.md`. |
| Delegation | Hermes sync/async mechanisms implemented; this harness's complete lifecycle is not proven | Existing sync/async tests live under `tests/tools/`, `tests/gateway/`, `tests/hermes_cli/`, and `tests/tui_gateway/`. The memd parent-child live receipt did not exercise background delivery or a subsequent parent turn. |
| Context formation | Implemented; current branch work remains unverified here | `memd/clients/python/context_builder.py`, `initial_context.py`, and `core_profile.py` provide the implementation. Several are uncommitted changes and corresponding tests exist in `tests/agent/`; they must be preserved and revalidated. No further optimization is in scope. |
| Native background review | Implemented with durable scheduling; partially verified | Detailed lifecycle and scheduling evidence is in `memd/NATIVE_REVIEW.md`; current behavior should be tested against the changed tree. |
| Prime experience/artifact persistence | Implemented; capture attached to Hermes turns | `memd/clients/python/prime_learning.py` persists experiences and candidates, evaluates paired fixture scores, rejects regressions, activates accepted versions, and supports rollback. `memd/tests/test_prime_learning.py` has 23 tests. `capture_turn` runs on `on_session_end` after every persisted turn (`agent/turn_finalizer.py`), gated by `learning.provider: prime` **and** `memory.provider: hermes-memd`. `memd/clients/python/task_harness.py` is invoked only by scripts. |
| Prime candidate generation/evaluation | Partial; live candidate path unverified | The reviewer is `ctx.llm.complete_structured` (aux task `hermes_memd_learning`); paired baseline and candidate runs go through `ctx.subagent_lifecycle`; validation tasks are `learning.prime.validation_tasks`; outcomes come from `/memd-learn label` or a `TaskHarness` evaluator. Fixed (HER-15): the label path now queues the configured automatic review, and the real memory-plugin loader now forwards public context members such as `ctx.llm` and `ctx.subagent_lifecycle`; see `tests/plugins/memory/test_provider_context.py` (no model call). **Open (source reading, not exercised):** a subagent parent is bound only during `AIAgent.run_conversation` (`agent/turn_facade.py`), so paired validation started from `/memd-learn` (manual or queued) is expected to fail with `No active Hermes parent session is available` once the reviewer proposes a candidate. A script-driven `TaskHarness` has the same limit unless a parent is bound when its review runs. No live model run covers the fixes. |
| Learning-provider abstraction | Implemented for `none` and `prime` | `learning` is in `DEFAULT_CONFIG` (`hermes_cli/config_defaults.py`) and validated in `hermes_cli/config.py`. `create_learning_provider` (`none` or `prime`) and the `LearningProvider` protocol are the seam; unknown names including `avo` fail clearly. No AVO implementation exists. |
| Unified task execution harness | Partially implemented | `memd/clients/python/task_harness.py` provides a provider-neutral execution callback with scoped active guidance and experience recording. `TaskHarness` itself is not wired into Hermes' task/session lifecycle; only scripts invoke it. Per-turn capture in normal sessions uses `capture_turn` instead. Benchmark adapters and scored tasks are deferred. |
| Logging, recovery, and reproducibility | Partial | Daemon logging, plugin errors, review job persistence and experiment/benchmark artifacts exist in their respective subsystems. A unified non-benchmark run record and end-to-end recovery report are not yet wired. |
| Documentation | Partial | Memory-specific docs contain implementation details and historical receipts. [PRIME_LEARNING.md](PRIME_LEARNING.md), [HARNESS_CONFIGURATION.md](HARNESS_CONFIGURATION.md) and [TEST_REPORT.md](TEST_REPORT.md) exist. |

## User-state and evidence limits

- The existing worktree contains user changes in agent, context, tests, and docs; none
  were reset or reverted.
- This audit does not claim current-tree pass status from historical receipts.
- No memory benchmark, benchmark adapter, benchmark score, or performance experiment
  was executed or changed.
- No real-model result is claimed in this audit.
- Current-tree verification run: Rust Windows GNU workspace tests, 38 passed; Python
  `memd/tests`, 32 passed and 2 native-Unix tests skipped. These are the original audit
  receipts. The canonical Hermes suite, which could not start then, has since run; see
  [REMAINING_BLOCKERS.md](REMAINING_BLOCKERS.md).
