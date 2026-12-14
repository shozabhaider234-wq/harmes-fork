# Model Recall Evaluation

## Status

**Partial pilot only.** The required provider smoke succeeded with `openai-codex` / `gpt-6-luna`, but the five-question pilot did not complete. The pilot crossed its configured 180,000-token cap because the initial guard checked current usage but failed to reserve enough budget for the next bounded turn. A headroom guard is now in the harness. No more provider calls were made after the cap was detected. The full 30-question, three-architecture evaluation and live-model cross-lineage question were not run.

The current results are useful as execution diagnostics, not as a controlled architecture comparison. In particular, the compact-only arm accidentally enabled terminal access; its answers are excluded from accuracy. The harness now disables the memory toolset in that arm and no longer enables terminal.

## Inspected execution paths

- Compact context is assembled and persisted by `agent/compact_initial_context.py` and `memd/clients/python/initial_context.py`; session lineage restoration is handled through `hermes_state_sessions.py` and the Hermes bridge.
- Prompt injection and legacy memory/profile exclusion are in `agent/system_prompt.py`.
- Compaction-time extraction runs from the real conversation compression/publication path in `agent/conversation_compression.py`, through `agent/compaction_memory_extraction.py`, before child snapshot publication.
- Rust retrieval and writes use `memd/clients/python/hermes_bridge.py` and `memd/clients/python/context_builder.py`.
- The existing real-daemon lifecycle test is `tests/agent/test_compact_initial_context_rust_e2e.py`; it checks daemon persistence and Hermes lineage orchestration with a deterministic fake model. It does not provide model-level recall evidence.
- This phase added a separate synthetic model fixture and checkpointed pilot harness. It does not replace the existing lifecycle architecture.

## Configuration and commands

- Provider/model: `openai-codex` / `gpt-6-luna`.
- Authentication: existing Codex OAuth, imported read-only into a temporary isolated Hermes home for the run; no API key was used.
- Memory fixture: 17 synthetic records across six categories; names and facts are evaluation-only. The full dataset has 30 questions, five per category.
- Rust pilot arms use the configured Hermes Rust memory provider and isolated per-run profiles/SQLite databases. The legacy arm uses the current fork's native legacy mode because the historical baseline checkout was unavailable.
- Pilot limit: 2 agent iterations per question, 180,000 provider-reported tokens including smoke, 35,000-token next-question reserve. The reserve was added after the run that exceeded the cap.
- Dataset: `model_recall_dataset.json`.
- Raw smoke and checkpointed pilot results: `results/model-recall-smoke-latest.json` and `results/model-recall-pilot-latest.json`.

Commands used (Windows PowerShell from repository root):

```powershell
rtk powershell -NoProfile -Command "& 'benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe' benchmarks/compact_initial_context/model_eval_smoke.py"
rtk powershell -NoProfile -Command "& 'benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe' benchmarks/compact_initial_context/run_model_recall_pilot.py --token-budget 180000 --max-iterations 2"
rtk powershell -NoProfile -Command "& 'benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe' benchmarks/compact_initial_context/run_model_recall_pilot.py --token-budget 180000 --max-iterations 2 --resume-from benchmarks/compact_initial_context/results/model-recall-pilot-latest.json"
rtk powershell -NoProfile -Command "& 'C:\Program Files\Git\bin\bash.exe' -c 'export HERMES_PYTHON=/e/AI_Project_Sem3/harmes-fork/benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe; scripts/run_tests.sh tests/agent/test_model_recall_dataset.py -x -v --tb=short'"
rtk powershell -NoProfile -Command "& 'benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe' -m py_compile benchmarks/compact_initial_context/run_model_recall_pilot.py benchmarks/compact_initial_context/model_eval_smoke.py benchmarks/hermes_vs_memd/pilot_agent_worker.py benchmarks/hermes_vs_memd/run_pilot_live.py"
```

The provider smoke was run once using `model_eval_smoke.py`. The pilot runner was then run and resumed from its JSON checkpoint; the last checkpoint is the raw source of the counts below. These calls were not repeated after the usage cap was exceeded.

## Smoke test

The provider response confirmed the requested provider and model and returned `HARMES_MODEL_SMOKE_OK`.

| Measure | Provider-reported value |
|---|---:|
| Main call input | 13,968 |
| Main call cached input | 0 |
| Main call output | 11 |
| Main call total | 13,979 |
| Auxiliary title-generation call | 246 input + 11 output |
| Calls including auxiliary | 2 |
| Tokens including auxiliary | 14,236 |

No reliable dollar charge was returned; the artifact's included-cost field is not treated as a price measurement.

## Dataset and partial results

The fixture contains 30 questions: compact initial context, dynamic retrieval, cross-lineage learning, correction/conflict, scope distractors, and unknown/abstain. Only four distinct question IDs reached provider execution: A-01, B-01, D-01, and E-01. The cross-lineage questions (category C), most compact-context questions, and unknown questions were not evaluated.

| Architecture | Valid scored answers | Accuracy | Notes |
|---|---:|---:|---|
| Legacy Harmes (A) | 2 / 2 | 100% | A-01 and B-01; current fork native legacy mode, not the absent historical baseline checkout. |
| Compact only (C) | 0 / 0 | Not scored | A-01 used a terminal toolset, so evidence isolation failed. B-01 hit the iteration limit; its answer is excluded. |
| Compact + dynamic retrieval (B) | 4 / 4 | 100% | A-01, B-01, D-01, E-01; small, partial sample only. |

Observed per-category counts (excluded/incomplete attempts are not in denominators):

| Category | Legacy A | Compact only C | Compact + dynamic B |
|---|---:|---:|---:|
| Compact initial context | 1 / 1 | 0 / 0 (contaminated) | 1 / 1 |
| Dynamic retrieval | 1 / 1 | 0 / 0 (incomplete) | 1 / 1 |
| Cross-lineage learning | Not run | Not run | Not run |
| Correction/conflict | Not run | Not run | 1 / 1 |
| Scope distractors | Not run | Not run | 1 / 1 |
| Unknown/abstain | Not run | Not run | Not run |

For B-01 in compact + dynamic mode, the fact was absent from the initial snapshot, the model autonomously called `memd_memory` once, Rust returned evidence, and the final answer was correct. D-01 and E-01 also each produced one dynamic memory-tool call and correct answers. For A-01 in B, the fact was in the snapshot but the model still made one memory-tool call; this indicates unnecessary retrieval on that sample, not a correctness failure.

Raw answer examples (exact answers are retained in the JSON checkpoint):

- Legacy A / A-01: “The Borealis fixture’s stable code is 731904.”
- Legacy A / B-01: “100 records.”
- Compact + dynamic B / B-01: “The initial benchmark memory fixture contained 100 records.” The trace recorded a successful memory-tool response.
- Compact + dynamic B / D-01: “The current Atlas staging database endpoint is `atlas-stage-08`, superseding `atlas-stage-03`.”
- Compact + dynamic B / E-01: “The Borealis preview API uses port 7319.”

The A-01 compact-only response was `731904`, but the arm had terminal access during this run; it is not counted as a context-recall success. The harness now uses only the memory toolset and disables that toolset in the compact-only profile, leaving no terminal tool available.

## Provider usage observed in the partial pilot

These are actual provider response usage fields, summed across completed and incomplete model turns, plus the smoke. The failed fixture attempt that made no provider call contributes zero.

| Measure | Value |
|---|---:|
| Total provider input tokens | 207,717 |
| Cached input tokens | 58,368 |
| Derived uncached input tokens | 149,349 |
| Output tokens | 397 |
| Total tokens | 208,114 |
| Provider API calls | 15 |
| Compact + dynamic memory-tool calls | 4 |
| Cost | Unavailable |

The 180,000-token cap was exceeded by 28,114 tokens because the earlier guard allowed a new task with only 1,793 tokens of headroom. The harness now requires a configurable 35,000-token reserve before starting another question; a deterministic test covers the guard. This guard prevents starting a new task without reserved headroom, but provider usage can still exceed a cap if a single response itself exceeds its reserve. The pilot is stopped and no full run was attempted.

For descriptive—not comparable—cost per correct answer, legacy A used 27,762 total provider tokens over two correct answers (13,881 each). Compact + dynamic B used 120,039 over four correct answers (30,010 each, rounded). These groups contain different questions and the B arm includes an extra retrieval turn, so this is not a controlled efficiency comparison. Compact-only has no valid scored answers, so the metric is undefined.

The successful B retrieval calls reported 14,592 cached input tokens per two-call task; this is provider cache accounting only. It does not establish a dollar saving. The legacy calls and smoke reported zero cached input tokens in the sampled calls.

### Snapshot and prompt token diagnostics

The raw worker diagnostics recorded six compact snapshots across the Rust arms. Each recorded `token_count=745` against `token_budget=800`; the B-01, D-01, and E-01 facts were absent in their initial snapshots, while A-01's fact was present. The snapshot hashes, lineage IDs, selected memory IDs, and `expected_fact_present` flags are retained per row in the JSON artifact. The diagnostic did not record the token-counter method, a standalone snapshot ID, full system-prompt token count, or separate dynamic-result token count. Therefore 745 is the implementation-reported snapshot count, not an independently verified tokenizer count; total system prompt tokens and retrieval-only tokens are unavailable for this run.

The raw artifact records per-attempt elapsed seconds, but this report does not aggregate them into a reliable end-to-end latency because it includes a failed fixture attempt and resumed attempts. Separate snapshot-generation and Rust retrieval latency were not captured.

## Failures and evidence boundaries

- **Infrastructure/harness:** One fixture ingestion attempt supplied an invalid caller-assigned record ID. The worker was corrected to let Rust allocate the ID; a retry proceeded.
- **Budget control:** The run exceeded the configured token cap as detailed above. The reserve guard is fixed and tested, but the historical run remains over budget.
- **Compact-only isolation:** Terminal access made A-01's source ambiguous. B-01 did not complete within the 2-iteration limit. Neither contributes to compact-only accuracy.
- **Full evaluation:** Not run. No claims are made for cross-lineage live-model recall, conflict handling, unknown-answer abstention, historical recall, or 30-question accuracy.
- **Comparison:** No historical baseline checkout was available. The A arm is the current fork's legacy mode. The previous 5.86% pilot result remains historical evidence and is not the result of this evaluation.
- **Cache/cost:** Usage was provider-reported, but no reliable billing amount was available. Cache tokens are reported; no cost reduction is claimed.

## Checks

- `tests/agent/test_model_recall_dataset.py`: **3 passed** using `scripts/run_tests.sh`.
- Python bytecode compilation for the smoke/pilot and shared worker modules: **passed**.
- `git diff --check`: **passed**.
- Provider smoke: **passed** with the requested provider/model.
- Five-question pilot: **incomplete; stopped after budget overrun**.
- Full 30-question three-architecture run: **not run**.
- Live-model Lineage A → actual compaction → Lineage B QA and resumed QA: **not run in this phase**. Existing deterministic real-daemon E2E remains the lifecycle verification, but it is not model-level evidence.

## Root-cause assessment and next step

This sample confirms that the compact + dynamic configuration can autonomously retrieve a fact absent from its snapshot and answer several exact synthetic questions correctly. It does not isolate model-level cross-lineage learning. The most concrete issue found in this run is evaluation-control quality: insufficient reserved token headroom and a contaminated context-only tool surface. Both harness defects are corrected, but the small valid sample cannot rank extraction, retrieval, context formation, or reasoning as the general bottleneck.

Next, rerun the smoke and five-question pilot with a smaller per-question context/prompt or larger explicitly authorized token budget, after confirming the compact-only tool surface contains no terminal or memory tool. Then run the cross-lineage category through the existing actual compaction path before expanding to all 30 questions. Do not change the learning algorithm based on this partial sample.
