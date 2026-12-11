# Memory-architecture benchmark (original Hermes vs our complete architecture)

Benchmark-**inspired** memory evaluation (not official MemoryAgentBench / MemoryArena / LongMemEval workloads or scores). All content is original,
synthetic and deterministic. Report: `docs/research/memory-architecture-benchmark.md`.

## What is measured
Real `hermes chat -q` processes, model `gpt-6-luna` through the existing `openai-codex` OAuth provider, for both arms:

* **Arm A** - original Hermes pinned at `f42f579cf8bac4918ac9599bece71618afadd846` (native memory, session history/`session_search`, native learning).
* **Arm B** - this fork (`memd/single-memd-tool`): Rust memd daemon, INT8 embeddings, compact snapshot, task prefetch, single `memd_memory` tool,
  background LLM reconciliation, durable review scheduling, trajectory procedural learning. Exact config in `results/*/meta-*.json` and
  `benchmarks/complete_architecture/common.py` (reused unchanged, so the architecture is identical to the completed 360-run benchmark).

Every token comes from an HTTP-level tap (`tap/sitecustomize.py`, identical for both arms, extends the complete-architecture tap with gold-evidence
tracking) so memory extraction, reconciliation, learning, title generation and background reviews are counted.

## Suites (78 scored objectives per repetition)
| Suite | Objectives | Source of the workload |
|---|---:|---|
| A MemoryAgentBench-inspired | 24 | A1 accurate retrieval (6), A2 test-time learning (6), A3 long-range understanding (6), A4 conflict resolution (6) |
| B LongMemEval-inspired | 30 | B1 extraction, B2 multi-session, B3 temporal, B4 knowledge updates, B5 abstention (6 each) |
| C MemoryArena-inspired | 24 | 4 interdependent workflows x 6 objectives: stateful API (Parcelhub), preference-constrained planning, wiki navigation, hidden-rule harbour scheduler |

* `world.py` - deterministic generator: 6 project histories (2 small ~8k, 2 medium ~24k, 2 large ~48k history tokens), each with 8 questions (one per static
  competency: A1, A3, A4, B1-B5). Facts are embedded in pasted notes / chat requests among semantically similar distractors; evidence is spread over early, middle and late
  parts of the history. Gold tokens and distractor tokens are recorded per question. `scoring.py` - deterministic scorers (exact, integer, set, ordered list, JSON).
* `suite_a2.py` - six experience->evaluation pairs (silent per-request cap, project test convention, ack-timeout idempotency key, conditional EU-cents rule, failure-derived epoch refresh, bisection strategy).
* `suite_c.py` - the four workflows with local HTTP services / catalog fixtures and independent verifiers; reuses the `Objective/Workflow` model of the complete-architecture runner.
* `runner.py`, `jobs.py` - execution. Static suites: a history is ingested session by session into one profile (every session = a new process), the post-ingestion profile is
  kept, and **each question runs in its own isolated copy** in a fresh workspace (a question can never teach the next one). Ingestion cost is recorded once per history and amortized
  per question in the analysis. A2: experience session (+ at most one standardized correction), then the evaluation task on different fixtures in a new session. Arena: persistent profile,
  one new session per objective, at most one standardized feedback message after a failure, drain pass at the end.
* No fact, memory or procedure is ever inserted by the harness; the architectures decide what to store. Background reviews run through their own scheduling and the tap's drain
  executes any durable review job left at process exit (identical hook for both arms).
* `validate_static.py`, `validate_suite.py` - reference passes, wrong/partial/empty answers fail, gold evidence present in the history and absent from prompts. Results in `validation/`.
* `freeze.py` - writes `MANIFEST.json` (sha256 of every fixture/scorer/runner/tap file and per-question metadata) before the scored runs.
* `analyze.py` - paired exact McNemar, history/workflow-clustered bootstrap CIs, per-competency / scale / evidence-distance / repetition breakdowns, retrieval diagnostics, failure taxonomy,
  cost split. `ram_scale.py` - 1/5/10 concurrent-agent RAM test (private USS and RSS, shared daemon).

## Reproduce
```powershell
python -m benchmarks.memory_architecture.validate_static
python -m benchmarks.memory_architecture.validate_suite
python -m benchmarks.memory_architecture.freeze
python -m benchmarks.memory_architecture.runner static --stage rep1-static --reps 1 --concurrency 2
python -m benchmarks.memory_architecture.runner a2     --stage rep1-a2     --reps 1 --concurrency 2
python -m benchmarks.memory_architecture.runner arena  --stage rep1-arena  --reps 1 --concurrency 2
python -m benchmarks.memory_architecture.analyze rep1-static rep1-a2 rep1-arena
```
Runs are resumable (completed cells are skipped); a provider limit stops a runner cleanly after 4 consecutive infrastructure failures and the cells stay incomplete. Credentials are
copied into throw-away profiles only for the lifetime of a run and deleted afterwards; they are never logged or committed.
