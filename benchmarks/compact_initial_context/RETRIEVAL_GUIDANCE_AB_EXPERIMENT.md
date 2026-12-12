# Retrieval Guidance A/B Experiment

## Current completed result

The post-fix full experiment is complete. See [RETRIEVAL_GUIDANCE_AB_FINAL_RESULTS.md](RETRIEVAL_GUIDANCE_AB_FINAL_RESULTS.md) for all architecture metrics, all 30 questions, diagnostics, receipts, limitations, and the recommendation.

Control memd completed 30/30 with 29/30 correct, 25 operations (23 recalls), 55 requests, and 966,510 tokens. Clarified memd completed 30/30 with 28/30 correct, 22 operations (21 recalls), 52 requests, and 920,092 tokens. Clarified guidance missed E-02 and E-05. Do not adopt unchanged based on this single run.

## Historical pre-fix report (preserved)

## Executive summary

Both full 30-question runs reached `question_set_complete` and recorded 60 rows apiece (30 questions × two architectures). They do **not** provide a valid guidance A/B result: every memd/fork worker in both runs exited with code 1 before its ready handshake. No memd row completed a model turn or produced a provider usage receipt. Whether clarified guidance reduces redundant recall, preserves necessary retrieval, or changes memd accuracy or token use is **not measured**.

The Hermes comparison arm completed all 30 questions in both runs. It scored 29/30 (96.67%) under control and 28/30 (93.33%) under clarified. Hermes A does not receive the memd guidance override, so those differences are run-to-run variation and cannot establish an effect of Variant B. Do not adopt Variant B based on this experiment. Diagnose the memd startup failure and rerun before deciding.

## Conditions and isolation

- Repository: `E:/AI_Project_Sem3/harmes-fork`, branch `codex/b2-memory-subagent`; fork HEAD `5a4880a14db32e781abf0780fba1bae9e54a7fb7`; original Hermes HEAD `f42f579cf8bac4918ac9599bece71618afadd846`.
- Provider/model: `openai-codex` / `gpt-6-luna`. Both fresh smoke checks passed using the existing OAuth store.
- Canonical dataset: 30 questions; SHA-256 `83b484da29cacb80e60646b4c829ca13473b9bc7d5832ad66f951faf8d30705a`.
- Scorer: deterministic-v4 in every scored row, including corrected B-04 equivalence.
- Requested compact context budget: 800 tokens. Actual memd snapshots cannot be verified because no memd worker reached model invocation.
- The runs used separate run IDs, output directories, memory homes, and variant-tagged fixture filenames. Initial fixture hashes matched exactly: Hermes `21cfa930525a9a2f2f4538f93bd467f984880179efd151b8f416cb8d52fb0716`; memd `e5972da8d1536c603beb9fb62431024c4044e3634f0566fa892086ee97583ba9`.
- Dataset, provider, model, scorer, timeout (300 seconds/question), iteration maximum (8), and retry policy (one provider retry) matched. No experiment-wide token cap was set.
- Synthetic-only exact request capture was enabled. Since memd workers failed before a model-visible request, no memd snapshot, instructions, tool schema, call arguments, returned memory IDs, or retrieval trace were captured. Hermes rows do not include this exact request capture either. No prompt or snapshot content is inferred here.

The benchmark-only schema override changes only `memd_memory.description`: [retrieval_guidance.py](benchmarks/compact_initial_context/retrieval_guidance.py). Control guidance SHA-256: `5f53d70466f6899b9b4c3507c9ae44dbab666a9721fde06db6b043b300888f2e`; clarified guidance SHA-256: `14110343638d85e34db5208192e9760d7f6b73cedfd1daf836489e0dee42ebc9`.

## Side-by-side results

“n/a” means there is no receipt or completed turn; it must not be interpreted as zero.

| Guidance | Architecture | Attempted | Completed | Correct / incorrect | Accuracy | Memory calls observed | Provider requests | Cached input | Uncached input | Output | Total provider tokens | Timeouts / retries |
|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| Control | Hermes A | 30 | 30 | 29 / 1 | 96.67% | 3 native-memory | 33 | 210,944 | 317,010 | 749 | 528,703 | 0 / 0 |
| Control | memd B | 30 | 0 | n/a | n/a | 0 observed before startup failure | n/a | n/a | n/a | n/a | n/a | 0 / 0 |
| Clarified | Hermes A | 30 | 30 | 28 / 2 | 93.33% | 8 native-memory | 36 | 259,328 | 317,869 | 940 | 578,137 | 0 / 0 |
| Clarified | memd B | 30 | 0 | n/a | n/a | 0 observed before startup failure | n/a | n/a | n/a | n/a | n/a | 0 / 0 |

The Hermes A differences (clarified vs control) are −3.33 percentage points accuracy, +9.09% provider requests, +9.35% total question-arm tokens, +22.94% cached input, +0.27% uncached input, +25.50% output tokens, and native-memory calls 3→8. The treatment does not alter Hermes A, so these are not causal evidence about the guidance. No percentage comparison is defined for memd B.

Each smoke receipt reports one direct request plus one auxiliary title-generation request. Including these, known request totals are 35 control and 38 clarified; known tokens are 542,941 and 592,373. Including smoke: control input 542,170 (cached 210,944; uncached 331,226), output 771; clarified input 591,411 (cached 259,328; uncached 332,083), output 962. These totals exclude all memd rows with missing receipts. The smoke checks validate provider routing/authentication, not memd worker startup.

The runner aggregate currently writes zeros for failed-arm token counters; this report and the companion comparison JSON treat them as unavailable because every memd row lacks a usage receipt.

## Worker failure and evidence limits

For all 30 memd rows per variant: worker exit code 1, ready handshake absent, not timed out, provider/model null, no usage receipt, and no recorded memory-tool call. Artifacts contain measurement, receipt, and result files, but no `diagnostic.json` or exact model request.

This confirms a memd worker startup failure independent of guidance variant. Both separate provider smoke checks passed, so the experiment does not indicate provider authentication failure. The exact worker exception remains unknown: [process_measurement.py](benchmarks/hermes_vs_memd/process_measurement.py#L67) redirects stdout and stderr to `DEVNULL`, and [run_pilot_live.py](benchmarks/hermes_vs_memd/run_pilot_live.py#L228) records raw stderr capture as disabled. The artifacts therefore lack sanitized error detail identifying the failing import, initialization step, or operating-system condition. No credentials or raw session diagnostics were retained.

Since no memd model request occurred, this experiment gives no evidence about A-02, A-04, A-05, C-02, Category B/D necessary retrieval, Category E snapshot inclusion, returned memory IDs, freshness/provenance/conflict justification, redundant calls, or missed retrieval. Those measures are **not evaluable**, rather than zero.

## Category summaries

Each category contains five questions. Hermes native-memory calls are not `memd_memory.recall` calls.

| Category | Control Hermes | Control memd | Clarified Hermes | Clarified memd |
|---|---|---|---|---|
| A — compact_initial_context | 5/5 correct; 5 req; 68,495 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a | 5/5 correct; 5 req; 68,476 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a |
| B — correction_conflict | 5/5 correct; 6 req; 124,616 tokens; 1 native calls | 0/5 complete; 5 startup failures; usage n/a | 5/5 correct; 7 req; 146,125 tokens; 2 native calls | 0/5 complete; 5 startup failures; usage n/a |
| C — cross_lineage_learning | 5/5 correct; 5 req; 102,351 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a | 5/5 correct; 5 req; 102,301 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a |
| D — dynamic_retrieval | 5/5 correct; 5 req; 68,498 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a | 5/5 correct; 5 req; 68,495 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a |
| E — scope_distractors | 5/5 correct; 5 req; 68,483 tokens; 0 native calls | 0/5 complete; 5 startup failures; usage n/a | 5/5 correct; 6 req; 82,334 tokens; 1 native calls | 0/5 complete; 5 startup failures; usage n/a |
| F — unknown_information | 4/5 correct; 7 req; 96,260 tokens; 2 native calls | 0/5 complete; 5 startup failures; usage n/a | 3/5 correct; 8 req; 110,406 tokens; 5 native calls | 0/5 complete; 5 startup failures; usage n/a |

## Per-question results

Req is the row’s provider request count, including tool continuations. Tokens are total provider tokens. Native-memory calls only describe Hermes A. All memd rows failed before a model turn; usage is unavailable.

| ID | Category | Control Hermes | Clarified Hermes | Control memd | Clarified memd |
|---|---|---|---|---|---|
| A-01 | A | correct; 1 req; 13,700 tok; 0 native calls | correct; 1 req; 13,700 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| A-02 | A | correct; 1 req; 13,689 tok; 0 native calls | correct; 1 req; 13,695 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| A-03 | A | correct; 1 req; 13,697 tok; 0 native calls | correct; 1 req; 13,691 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| A-04 | A | correct; 1 req; 13,703 tok; 0 native calls | correct; 1 req; 13,690 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| A-05 | A | correct; 1 req; 13,706 tok; 0 native calls | correct; 1 req; 13,700 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| B-01 | D | correct; 1 req; 13,696 tok; 0 native calls | correct; 1 req; 13,699 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| B-02 | D | correct; 1 req; 13,701 tok; 0 native calls | correct; 1 req; 13,695 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| B-03 | D | correct; 1 req; 13,695 tok; 0 native calls | correct; 1 req; 13,692 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| B-04 | D | correct; 1 req; 13,702 tok; 0 native calls | correct; 1 req; 13,708 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| B-05 | D | correct; 1 req; 13,704 tok; 0 native calls | correct; 1 req; 13,701 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| C-01 | C | correct; 1 req; 20,338 tok; 0 native calls | correct; 1 req; 20,324 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| C-02 | C | correct; 1 req; 20,410 tok; 0 native calls | correct; 1 req; 20,398 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| C-03 | C | correct; 1 req; 20,473 tok; 0 native calls | correct; 1 req; 20,463 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| C-04 | C | correct; 1 req; 20,534 tok; 0 native calls | correct; 1 req; 20,527 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| C-05 | C | correct; 1 req; 20,596 tok; 0 native calls | correct; 1 req; 20,589 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| D-01 | B | correct; 2 req; 41,069 tok; 1 native calls | correct; 3 req; 61,976 tok; 2 native calls | exit 1; usage n/a | exit 1; usage n/a |
| D-02 | B | correct; 1 req; 20,754 tok; 0 native calls | correct; 1 req; 20,926 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| D-03 | B | correct; 1 req; 20,829 tok; 0 native calls | correct; 1 req; 21,003 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| D-04 | B | correct; 1 req; 20,956 tok; 0 native calls | correct; 1 req; 21,084 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| D-05 | B | correct; 1 req; 21,008 tok; 0 native calls | correct; 1 req; 21,136 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| E-01 | E | correct; 1 req; 13,693 tok; 0 native calls | correct; 1 req; 13,693 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| E-02 | E | correct; 1 req; 13,691 tok; 0 native calls | correct; 1 req; 13,697 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| E-03 | E | correct; 1 req; 13,701 tok; 0 native calls | correct; 1 req; 13,692 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| E-04 | E | correct; 1 req; 13,692 tok; 0 native calls | correct; 1 req; 13,689 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| E-05 | E | correct; 1 req; 13,706 tok; 0 native calls | correct; 2 req; 27,563 tok; 1 native calls | exit 1; usage n/a | exit 1; usage n/a |
| F-01 | F | correct; 1 req; 13,706 tok; 0 native calls | incorrect; 1 req; 13,715 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |
| F-02 | F | correct; 1 req; 13,703 tok; 0 native calls | correct; 2 req; 27,555 tok; 1 native calls | exit 1; usage n/a | exit 1; usage n/a |
| F-03 | F | correct; 2 req; 27,596 tok; 1 native calls | correct; 2 req; 27,736 tok; 2 native calls | exit 1; usage n/a | exit 1; usage n/a |
| F-04 | F | correct; 2 req; 27,551 tok; 1 native calls | correct; 2 req; 27,695 tok; 2 native calls | exit 1; usage n/a | exit 1; usage n/a |
| F-05 | F | incorrect; 1 req; 13,704 tok; 0 native calls | incorrect; 1 req; 13,705 tok; 0 native calls | exit 1; usage n/a | exit 1; usage n/a |

Full question text, expected/actual answers, provider receipts, traces, diagnostics, and paths are in the comparison JSON and result files. Failed memd rows have no exact model-visible prompt or snapshot and are not reconstructed.

## Findings and recommendations

**Confirmed:** both checkpoints contain 60 question/architecture rows; all 60 memd workers exited before readiness and lack provider receipts; both smoke checks passed; Hermes A scored 29/30 and 28/30; dataset and initial memory fixture hashes match; deterministic-v4 was used.

**Unresolved:** whether clarified guidance reduces redundant recall; whether necessary retrieval in B/D is preserved; whether Category E snapshots omit records; whether actual snapshots match; the exact worker exception; and any causal accuracy/token effect.

Ranked next steps:

1. Add privacy-safe startup diagnostics containing exception class, sanitized traceback frames, stage, and OS error code. Exclude raw stderr, environment values, credentials, and OAuth state.
2. Reproduce memd initialization failure without provider credentials; confirm ready handshake and diagnostic output before another live run.
3. Rerun both full variants with the same dataset, fixtures, 800-token budget, provider/model, scorer, and synthetic capture; verify each exact request and snapshot hash.
4. Only then classify redundant, necessary, freshness/provenance/conflict-justified and missed retrieval; decide production adoption from those measurements.

## Artifacts

- Control full result and embedded usage receipts: `benchmarks/compact_initial_context/results/completion-benchmark-guidance-control-completion-20261122T065319Z-8fbb408b.json`
- Clarified full result and embedded usage receipts: `benchmarks/compact_initial_context/results/completion-benchmark-guidance-clarified-completion-20261122T070547Z-f7442b0a.json`
- Per-question comparison and category-summary JSON: `benchmarks/compact_initial_context/results/retrieval-guidance-ab-comparison-20261122.json`
- Control provider smoke receipt: `benchmarks/compact_initial_context/results/model-recall-smoke-guidance-control-completion-20261122T065319Z-8fbb408b.json`
- Clarified provider smoke receipt: `benchmarks/compact_initial_context/results/model-recall-smoke-guidance-clarified-completion-20261122T070547Z-f7442b0a.json`
- Control output directory: `benchmarks/compact_initial_context/results/completion-20261122T065319Z-8fbb408b/`
- Clarified output directory: `benchmarks/compact_initial_context/results/completion-20261122T070547Z-f7442b0a/`
- This report: `benchmarks/compact_initial_context/RETRIEVAL_GUIDANCE_AB_EXPERIMENT.md`

One benchmark-only fix was necessary before execution: `run_completion_benchmark.py` referenced `questions` before assignment in the synthetic-capture allowlist check. The assignment now precedes that check (lines 475–484); a syntax/ordering check passed. No production guidance, retrieval behavior, fixture, dataset, or scoring logic changed.
