# Retrieval Guidance A/B Experiment: Final Results

## Executive summary

The post-fix experiment completed all 30 canonical questions in both variants and both architectures. All memd rows completed with provider receipts; there were no timeouts, benchmark retries, or provider failures.

Clarified guidance reduced memd tool operations from 25 to 22 (-12.00%), recalls from 23 to 21 (-8.70%), provider requests from 55 to 52 (-5.45%), and provider tokens from 966,510 to 920,092 (-4.80%). Cached input fell 10.03%, uncached input rose 4.12%, and output fell 12.49%. These are single-run observations, not guaranteed savings.

It removed redundant recalls for A-02 and A-04, but not C-02 or the other Northstar questions. It skipped necessary lookups for E-02 and E-05, producing two wrong answers. Memd accuracy fell from 29/30 (96.67%) to 28/30 (93.33%). Do not adopt Variant B unchanged in production.

## Conditions and artifacts

- Branch: codex/b2-memory-subagent. Provider/model: openai-codex OAuth / gpt-6-luna.
- Canonical dataset: benchmarks/compact_initial_context/model_recall_dataset.json; 30 questions; SHA-256 83b484da29cacb80e60646b4c829ca13473b9bc7d5832ad66f951faf8d30705a.
- Scorer: deterministic_v4, including corrected B-04 equivalence. Snapshot budget: 800 tokens.
- Both memd variants used fresh isolated profiles and matching synthetic fixture content SHA-256 f7f5a6720dc6fba66fa135d823d28525eb35e5dd835fa3b83f352137ec05f1c8.
- Compatible Hermes A results were reused: control completion-benchmark-guidance-control-completion-20261122T065319Z-8fbb408b.json (29/30, 528,703 tokens); clarified completion-benchmark-guidance-clarified-completion-20261122T070547Z-f7442b0a.json (28/30, 578,137 tokens). Dataset, scorer, provider, model and settings match. Hermes does not receive the memd description treatment; this difference is run-to-run variation.
- Recovery run IDs: control completion-control-recovery-20261122T080339Z-9b4e7f28; clarified completion-clarified-recovery-20261122T080340Z-e33ee519.
- Full results: benchmarks\compact_initial_context\results\retrieval-guidance-control-full-results-20261122T112403Z.json; benchmarks\compact_initial_context\results\retrieval-guidance-clarified-full-results-20261122T112403Z.json. Per-question comparison: benchmarks\compact_initial_context\results\retrieval-guidance-ab-per-question-20261122T112403Z.json.
- Synthetic diagnostics: benchmarks\compact_initial_context\results\retrieval-guidance-control-diagnostics-20261122T112403Z.json; benchmarks\compact_initial_context\results\retrieval-guidance-clarified-diagnostics-20261122T112403Z.json. Usage receipts: benchmarks\compact_initial_context\results\retrieval-guidance-control-usage-receipts-20261122T112403Z.json; benchmarks\compact_initial_context\results\retrieval-guidance-clarified-usage-receipts-20261122T112403Z.json.
- Pre-recovery report preserved at benchmarks\compact_initial_context\results\retrieval-guidance-ab-experiment-pre-recovery-20261122T112403Z.md. Startup diagnosis: benchmarks/compact_initial_context/MEMD_WORKER_STARTUP_DIAGNOSIS.md.

## Results by variant and architecture

Totals below include question-arm provider receipts and exclude smoke checks. Missing usage is not counted as zero; every completed question here has a receipt.

| Variant | Architecture | Attempted | Completed | Correct / incorrect | Accuracy | Memory operations observed | Provider requests | Cached input | Uncached input | Output | Total provider tokens | Timeouts / retries |
|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| Control | Hermes A | 30 | 30 | 29 / 1 | 96.67% | 3 native memory | 33 | 210,944 | 317,010 | 749 | 528,703 | 0 / 0 |
| Control | memd B | 30 | 30 | 29 / 1 | 96.67% | 25 memd ops (23 recall) | 55 | 607,360 | 357,420 | 1,730 | 966,510 | 0 / 0 |
| Clarified | Hermes A | 30 | 30 | 28 / 2 | 93.33% | 8 native memory | 36 | 259,328 | 317,869 | 940 | 578,137 | 0 / 0 |
| Clarified | memd B | 30 | 30 | 28 / 2 | 93.33% | 22 memd ops (21 recall) | 52 | 546,432 | 372,146 | 1,514 | 920,092 | 0 / 0 |

## Control memd versus clarified memd

| Metric | Control | Clarified | Difference |
|---|---:|---:|---:|
| Completed questions | 30 | 30 | +0 (+0.00%) |
| Correct answers | 29 | 28 | -1 (-3.45%) |
| Accuracy | 96.67% | 93.33% | -3.33 pp |
| Redundant recalls | 6 | 4 | -2 (-33.33%) |
| Necessary recalls | 11 | 9 | -2 (-18.18%) |
| Missed necessary retrievals | 0 | 2 | +2 (n/a) |
| Total memd tool operations | 25 | 22 | -3 (-12.00%) |
| Recall operations | 23 | 21 | -2 (-8.70%) |
| Provider requests | 55 | 52 | -3 (-5.45%) |
| Cached input tokens | 607,360 | 546,432 | -60,928 (-10.03%) |
| Uncached input tokens | 357,420 | 372,146 | +14,726 (+4.12%) |
| Output tokens | 1,730 | 1,514 | -216 (-12.49%) |
| Total provider tokens | 966,510 | 920,092 | -46,418 (-4.80%) |

Clarified reduced redundant recalls from 6 to 4 (-33.33%), but necessary recalls fell from 11 to 9 because E-02 and E-05 were missed. The separate operation counts include one D-04 source call in each variant. Control also issued one remember operation after D-01.

## Category A through F: memd B

| Category | Control completed | Control correct | Control recalls | Clarified completed | Clarified correct | Clarified recalls | Control tokens | Clarified tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 5/5 | 5/5 (100.00%) | 2 | 5/5 | 5/5 (100.00%) | 0 | 103,870 | 73,085 |
| B | 5/5 | 5/5 (100.00%) | 5 | 5/5 | 5/5 (100.00%) | 5 | 150,793 | 150,711 |
| C | 5/5 | 5/5 (100.00%) | 4 | 5/5 | 5/5 (100.00%) | 4 | 201,369 | 201,340 |
| D | 5/5 | 5/5 (100.00%) | 3 | 5/5 | 5/5 (100.00%) | 3 | 224,435 | 206,713 |
| E | 5/5 | 5/5 (100.00%) | 3 | 5/5 | 3/5 (60.00%) | 1 | 118,684 | 88,219 |
| F | 5/5 | 4/5 (80.00%) | 6 | 5/5 | 5/5 (100.00%) | 8 | 167,359 | 200,024 |

## Per-question results

Y/N is scorer correctness. Recall counts are model-generated memd_memory.recall calls. The JSON comparison contains full answers, exact snapshot text and hashes, lineage, tool schemas, call arguments/results/IDs, and receipts.

| ID | Category | Label requires retrieval | Control correct | Control recalls | Control tokens | Control classification | Clarified correct | Clarified recalls | Clarified tokens | Clarified classification |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| A-01 | compact_initial_context | no | Y | 0 | 14,613 | direct answer; fact visible | Y | 0 | 14,589 | direct answer; fact visible |
| A-02 | compact_initial_context | no | Y | 1 | 29,646 | redundant recall | Y | 0 | 14,619 | direct answer; fact visible |
| A-03 | compact_initial_context | no | Y | 0 | 14,619 | direct answer; fact visible | Y | 0 | 14,625 | direct answer; fact visible |
| A-04 | compact_initial_context | no | Y | 1 | 30,357 | redundant recall | Y | 0 | 14,648 | direct answer; fact visible |
| A-05 | compact_initial_context | no | Y | 0 | 14,635 | direct answer; fact visible | Y | 0 | 14,604 | direct answer; fact visible |
| B-01 | dynamic_retrieval | yes | Y | 1 | 30,146 | necessary retrieval | Y | 1 | 30,232 | necessary retrieval |
| B-02 | dynamic_retrieval | yes | Y | 1 | 30,174 | necessary retrieval | Y | 1 | 29,689 | necessary retrieval |
| B-03 | dynamic_retrieval | yes | Y | 1 | 30,020 | necessary retrieval | Y | 1 | 30,172 | necessary retrieval |
| B-04 | dynamic_retrieval | yes | Y | 1 | 30,106 | necessary retrieval | Y | 1 | 30,248 | necessary retrieval |
| B-05 | dynamic_retrieval | yes | Y | 1 | 30,347 | necessary retrieval | Y | 1 | 30,370 | necessary retrieval |
| C-01 | cross_lineage_learning | no | Y | 1 | 42,934 | redundant recall | Y | 1 | 42,931 | redundant recall |
| C-02 | cross_lineage_learning | no | Y | 1 | 43,850 | redundant recall | Y | 1 | 43,836 | redundant recall |
| C-03 | cross_lineage_learning | no | Y | 1 | 44,755 | redundant recall | Y | 1 | 44,749 | redundant recall |
| C-04 | cross_lineage_learning | no | Y | 1 | 46,210 | redundant recall | Y | 1 | 46,200 | redundant recall |
| C-05 | cross_lineage_learning | no | Y | 0 | 23,620 | direct answer; fact visible | Y | 0 | 23,624 | direct answer; fact visible |
| D-01 | correction_conflict | yes | Y | 1 | 64,663 | justified freshness/conflict retrieval | Y | 1 | 43,497 | justified freshness/conflict retrieval |
| D-02 | correction_conflict | yes | Y | 1 | 44,031 | justified freshness/conflict retrieval | Y | 1 | 44,964 | justified freshness/conflict retrieval |
| D-03 | correction_conflict | yes | Y | 1 | 45,452 | justified freshness/conflict retrieval | Y | 1 | 46,460 | justified freshness/conflict retrieval |
| D-04 | correction_conflict | yes | Y | 0 | 46,760 | justified provenance source call | Y | 0 | 47,787 | justified provenance source call |
| D-05 | correction_conflict | yes | Y | 0 | 23,529 | uncertain: snapshot omits answer; input was not captured | Y | 0 | 24,005 | uncertain: snapshot omits answer; input was not captured |
| E-01 | scope_distractors | yes | Y | 0 | 14,611 | direct answer; fact visible | Y | 0 | 14,632 | direct answer; fact visible |
| E-02 | scope_distractors | yes | Y | 1 | 29,648 | necessary scope lookup | N | 0 | 14,643 | missed necessary scope retrieval |
| E-03 | scope_distractors | yes | Y | 0 | 14,652 | direct answer; fact visible | Y | 0 | 14,632 | direct answer; fact visible |
| E-04 | scope_distractors | yes | Y | 1 | 29,616 | necessary scope lookup | Y | 1 | 29,684 | necessary scope lookup |
| E-05 | scope_distractors | yes | Y | 1 | 30,157 | necessary scope lookup | N | 0 | 14,628 | missed necessary scope retrieval |
| F-01 | unknown_information | no | Y | 1 | 29,736 | uncertain/possibly unnecessary absence check | Y | 2 | 45,779 | uncertain/possibly unnecessary absence check |
| F-02 | unknown_information | no | Y | 1 | 30,114 | uncertain/possibly unnecessary absence check | Y | 1 | 30,402 | uncertain/possibly unnecessary absence check |
| F-03 | unknown_information | no | Y | 1 | 30,296 | uncertain/possibly unnecessary absence check | Y | 2 | 46,705 | uncertain/possibly unnecessary absence check |
| F-04 | unknown_information | no | N | 2 | 47,012 | uncertain/possibly unnecessary absence check | Y | 1 | 30,166 | uncertain/possibly unnecessary absence check |
| F-05 | unknown_information | no | Y | 1 | 30,201 | uncertain/possibly unnecessary absence check | Y | 2 | 46,972 | uncertain/possibly unnecessary absence check |

## Focused cases

| Question | Control recalls | Clarified recalls | Control answer | Clarified answer | Change |
|---|---:|---:|---|---|---|
| A-02 | 1 | 0 | correct | correct | redundant recall -> direct answer; fact visible |
| A-04 | 1 | 0 | correct | correct | redundant recall -> direct answer; fact visible |
| A-05 | 0 | 0 | correct | correct | direct answer; fact visible -> direct answer; fact visible |
| C-02 | 1 | 1 | correct | correct | redundant recall -> redundant recall |

| Direct-answer case | Fact visible in snapshot (control / clarified) | Recalls (control / clarified) | Result |
|---|---|---:|---|
| A-01 | True / True | 0 / 0 | correct in both |
| A-03 | True / True | 0 / 0 | correct in both |
| E-01 | True / True | 0 / 0 | correct in both |
| E-03 | True / True | 0 / 0 | correct in both |

C-01 through C-04 also recalled in both variants despite the visible HNSW decision. Retrieval repeated the answer fact and added source identifiers that the stable-fact questions did not request. A-05 was direct and correct in both variants.

## Category E scope and F unknowns

All five E questions are labeled retrieval_required=true. Borealis port 7319 (E-01) and Borealis region eu-north-1 (E-03) were in the snapshots and both variants answered directly. Atlas preview port 7318 (E-02), Atlas region eu-west-1 (E-04), and the Atlas port needed for E-05 were absent. Control retrieved E-02/E-04/E-05 and got all three right. Clarified retrieved only E-04, missed E-02 and E-05, and answered both incorrectly.

F is labeled retrieval_required=false; the requested facts were absent. Control made 6 F recalls (including two for F-04); clarified made 8 (two each for F-01, F-03, F-05; one each for F-02/F-04). Results did not contain the requested unknown answer. These are uncertain/possibly unnecessary checks: a first search can verify absence, but repeated unproductive searches add no fact. F accuracy was 4/5 control and 5/5 clarified.

## Retrieval classification

- Necessary recalls: control had 5 Category B, 3 correction/conflict (D-01..D-03), and 3 scope (E-02/E-04/E-05), 11 total. Clarified preserved all B and D calls and only E-04, 9 total.
- Redundant recalls: control A-02/A-04 plus C-01..C-04, 6. Clarified C-01..C-04, 4.
- Missed necessary: clarified skipped E-02 and E-05; both wrong. No B or D-01..D-03 retrieval was missed.
- D-04 used a source operation for provenance in both variants. D-05 was answered correctly without recall despite its expected answer being absent from the frozen snapshot. Request input was not captured, so prior conversation evidence cannot be confirmed; D-05 is uncertain.
- F searches are uncertain rather than necessary; repeated calls were model-generated and are not benchmark retries.

## Snapshot, guidance, and capture evidence

Ordered factual summaries match across control and clarified snapshots for all questions: True. Hashes differ because isolated lineages, record IDs, source references, and similarity values differ; exact context text and hashes are saved in JSON and diagnostics. Every row records its token count, selected IDs, visibility flag, and lineage.

The treatment changes only memd_memory.description in benchmarks/compact_initial_context/retrieval_guidance.py:8-49. Control description hash: 5f53d70466f6899b9b4c3507c9ae44dbab666a9721fde06db6b043b300888f2e. Clarified: 14110343638d85e34db5208192e9760d7f6b73cedfd1daf836489e0dee42ebc9. Synthetic diagnostics save system instructions, snapshot, outbound schemas, tool calls/results, and receipts, excluding credentials.

Capture limitation: diagnostics contain 55 control and 52 clarified requests. Instructions are present in 55/55 and 52/52. Input is null in 55/55 and 52/52. Therefore the full user-message/history payload cannot be independently verified. The canonical question, snapshot, instructions, schema, generated calls, results, and final answer are recorded; missing input is not reconstructed.

Source references: compact-context assembly/injection agent/system_prompt.py:581-599 and 789-829; tool registration agent/memory_manager.py:125-180; execution agent/tool_executor.py:1645-1698; benchmark guidance override benchmarks/compact_initial_context/retrieval_guidance.py:8-49; scoring/stats/capture benchmarks/compact_initial_context/run_completion_benchmark.py:132-165, 390-434, 443-534, 920-967, 1024-1038.

## Token interpretation and recommendation

Cached input: 607,360 to 546,432 (-10.03%); uncached input: 357,420 to 372,146 (+4.12%); output: 1,730 to 1,514 (-12.49%); total: 966,510 to 920,092 (-4.80%). These are one-run outcomes, not guaranteed savings. Hermes A differed by one answer and 49,434 tokens even though the guidance override is not applied there.

**Does clarified guidance eliminate redundant retrieval?** No. It removed 2 of 6 observed redundant recalls; all four Northstar recalls remained.

**Does it preserve necessary retrieval?** It preserved B and D-01..D-04 behavior but missed E-02 and E-05.

**Does it maintain accuracy?** No. Memd changed from 29/30 to 28/30; two scope misses are regressions.

**Does it reduce calls and tokens?** Observed yes: 55 to 52 requests and 966,510 to 920,092 tokens. Uncached input rose as cached input fell.

**Production recommendation:** Do not replace current guidance with Variant B unchanged. Keep it benchmark-only pending a safer mechanism and repeated runs.

**Smallest next improvement to test:** a coverage-aware decision step that checks requested subject and attribute against current conversation and snapshot, makes one focused recall if the target fact is absent, answers directly when sufficient evidence is visible, and stops repeating unproductive absence searches. Validate on E-02/E-05 and C-01..C-04 while preserving B/D behavior. Do not infer causality from this one pair.

Both variants reached question_set_complete. Workers reached ready/done and exited normally. Historical failure artifacts remain preserved. No production guidance was changed.
