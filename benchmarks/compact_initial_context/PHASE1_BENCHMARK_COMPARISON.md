# Phase 1 Benchmark Comparison

## Run and baseline

- Dataset: unchanged 30-question `model_recall_dataset.json`; the new checkpoint has 60 rows (30 per architecture).
- Provider/model: `openai-codex` / `gpt-6-luna`; all completed rows reported that route.
- Phase 1 result: `results/completion-benchmark-phase1-final-20261121T015341Z-62870b8b.json`, run ID `completion-20261121T015342Z-a32774b1`.
- First-attempt partial checkpoint: `results/completion-benchmark-phase1-20261121T010618Z-a2d711a3.json`; worker artifacts are retained in `results/completion-20261121T010618Z-240dd726/` and `results/completion-20261121T015342Z-a32774b1/`.
- Scoring baseline: `results/completion-benchmark-scored-v3.json`, run ID `completion-20261120T165210Z-5c372c04`.
- Raw checkpoint baseline: `results/completion-benchmark-latest.json`. It was restored after the run; its pre-run SHA-256 was `b168a76b2a9d13f42d0a1164365f9cd23a58d72c0e76ddf64b7b1528e65616e1`. The scored-v3 SHA-256 was `e2717d568f053d9c8f0e50b3836e8e94488fd087f203eb82cec23a769e1c66fa`.
- Byte-for-byte backup of the raw checkpoint: `results/completion-benchmark-baseline-preserved-resume-20261121T015341Z-62870b8b.json`.
- The runner initially stopped on an incomplete row because it dereferenced a missing `usage` object. The checkpoint was resumed after guarding that optional value. The initial partial checkpoint and each worker artifact remain saved. The resume recreated the correction-conflict lineage before D-05, so D-05’s lineage continuity differs from the original benchmark and its direct row comparison is confounded.

## Aggregate results

| Architecture and metric | Saved baseline | Phase 1 | Change |
|---|---:|---:|---:|
| Original Hermes correct / completed | 29 / 30 | 30 / 30 | +1 correct |
| Original Hermes provider tokens | 563,237 | 556,381 | -6,856 (-1.2%) |
| Original Hermes model calls | 35 | 35 | 0 |
| Original Hermes native memory calls | 6 | 7 | +1 |
| memd correct / completed / attempted | 30 / 30 / 30 | 28 / 29 / 30 | -2 correct; 1 timeout |
| memd provider input tokens | 1,058,407 | 1,094,390 | +35,983 (+3.4%) |
| memd cached input tokens | 612,736 | 679,040 | +66,304 (+10.8%) |
| memd uncached input tokens | 445,671 | 415,350 | -30,321 (-6.8%) |
| memd output tokens | 1,784 | 1,905 | +121 (+6.8%) |
| memd provider tokens | 1,060,191 | 1,096,295 | +36,104 (+3.4%) |
| memd model calls with usage receipts | 61 | 61 | 0 |
| memd tool calls | 31 | 32 | +1 |
| memd accuracy among completed responses | 30/30 (100%) | 28/29 (96.6%) | -3.4 pp |
| memd tokens per correct answer | 35,340 | 39,153 | +10.8% |

The score over all attempted Phase 1 questions is 28/30 (93.3%); the harness reports 28/29 among completed responses because D-03 did not complete. The 1,096,295-token total includes only observed usage receipts. D-03 has no complete provider usage receipt, so any unreported usage from that timeout is unknown.

## Per-question memd comparison

“Calls” are provider calls with recorded usage; “memory” is the count of `memd_memory` calls. The token delta is Phase 1 minus baseline.

| Question | Baseline tokens | Phase 1 tokens | Delta | Calls, baseline → Phase 1 | Memory calls, baseline → Phase 1 | Phase 1 score |
|---|---:|---:|---:|---:|---:|---|
| A-01 | 29,860 | 14,640 | -15,220 | 2 → 1 | 1 → 0 | Correct |
| A-02 | 29,774 | 29,670 | -104 | 2 → 2 | 1 → 1 | Correct |
| A-03 | 29,852 | 14,675 | -15,177 | 2 → 1 | 1 → 0 | Correct |
| A-04 | 29,913 | 29,720 | -193 | 2 → 2 | 1 → 1 | Correct |
| A-05 | 29,728 | 29,690 | -38 | 2 → 2 | 1 → 1 | Correct |
| B-01 | 29,907 | 30,243 | +336 | 2 → 2 | 1 → 1 | Correct |
| B-02 | 30,311 | 30,102 | -209 | 2 → 2 | 1 → 1 | Correct |
| B-03 | 30,509 | 30,190 | -319 | 2 → 2 | 1 → 1 | Correct |
| B-04 | 30,587 | 30,186 | -401 | 2 → 2 | 1 → 1 | Scored incorrect* |
| B-05 | 30,694 | 30,364 | -330 | 2 → 2 | 1 → 1 | Correct |
| C-01 | 42,787 | 42,885 | +98 | 2 → 2 | 1 → 1 | Correct |
| C-02 | 21,646 | 43,790 | +22,144 | 1 → 2 | 0 → 1 | Correct |
| C-03 | 43,806 | 68,376 | +24,570 | 2 → 3 | 1 → 2 | Correct |
| C-04 | 44,684 | 72,875 | +28,191 | 2 → 3 | 1 → 2 | Correct |
| C-05 | 45,570 | 50,553 | +4,983 | 2 → 2 | 1 → 1 | Correct |
| D-01 | 43,675 | 43,478 | -197 | 2 → 2 | 1 → 1 | Correct |
| D-02 | 64,927 | 68,776 | +3,849 | 3 → 3 | 2 → 2 | Correct |
| D-03 | 66,624 | — | — | 3 → no receipt | 2 → 0 recorded | Timed out |
| D-04 | 45,853 | 72,217 | +26,364 | 2 → 3 | 1 → 2 | Correct |
| D-05 | 23,410 | 43,439 | +20,029 | 1 → 2 | 0 → 1 | Correct; lineage differs |
| E-01 | 29,815 | 14,620 | -15,195 | 2 → 1 | 1 → 0 | Correct |
| E-02 | 29,834 | 29,598 | -236 | 2 → 2 | 1 → 1 | Correct |
| E-03 | 29,886 | 14,623 | -15,263 | 2 → 1 | 1 → 0 | Correct |
| E-04 | 29,781 | 30,254 | +473 | 2 → 2 | 1 → 1 | Correct |
| E-05 | 30,362 | 30,260 | -102 | 2 → 2 | 1 → 1 | Correct |
| F-01 | 29,874 | 30,298 | +424 | 2 → 2 | 1 → 1 | Correct |
| F-02 | 29,865 | 47,001 | +17,136 | 2 → 3 | 1 → 2 | Correct |
| F-03 | 30,491 | 46,837 | +16,346 | 2 → 3 | 1 → 2 | Correct |
| F-04 | 46,287 | 46,721 | +434 | 3 → 3 | 2 → 2 | Correct |
| F-05 | 29,879 | 30,214 | +335 | 2 → 2 | 1 → 1 | Correct |

\* B-04’s actual answer says the estimate is “roughly one token per four characters (character count ÷ 4),” while the expected answer is “characters divided by four.” The existing scorer marked it incorrect. The rubric was not changed; this looks semantically equivalent on manual inspection, so treat it as a possible scorer false negative rather than silently changing the score.

## What changed in retrieval behavior

- In A-01, A-03, E-01, and E-03, the expected fact was present in the compact snapshot; Phase 1 made no `memd_memory` call and used one provider call instead of two. The observed per-question reduction totals 60,855 tokens across those four questions.
- Other questions moved in the opposite direction. C-02 added a retrieval and a provider continuation; C-03, C-04, D-04, F-02, and F-03 each added a retrieval and a provider call. D-05 also added a retrieval, but the restarted lineage makes that comparison uncertain.
- The observed model-call total stayed at 61 because the four avoided continuations were offset by added continuations elsewhere and the D-03 failure. Memory calls rose from 31 to 32. Therefore the new instruction alone did not reduce aggregate calls or tokens in this run.
- The largest increases were C-04 (+28,191 tokens), D-04 (+26,364), C-03 (+24,570), and C-02 (+22,144). Each used an additional retrieval/continuation relative to baseline. The Phase 1 trace contains query fingerprints, result sizes, record counts, request/continuation token receipts, and snapshot-fact flags; raw query text was not enabled.

## Run limitations

- D-03 was reported as a question timeout after 1,325.8 seconds despite the configured 300-second limit. It has no provider usage receipt. This both makes the elapsed-time comparison unreliable and leaves its partial token usage unknown.
- The resume reset the in-memory lineage map. D-05 was therefore run in a newly prepared correction-conflict child lineage, while D-01 through D-04 used the original child. Its tokens and outcome remain reported but are not a strict same-lineage comparison.
- The score and token comparisons use the unchanged scored-v3 baseline and the unchanged Phase 1 rubric. No benchmark dataset or scoring results were overwritten: the original `latest` file was restored and a preserved copy was retained alongside the Phase 1 result.

## Conclusion

Phase 1 successfully avoided four known retrieval/continuation pairs, with 60,855 fewer observed tokens on those four questions. Other retrievals and continuations offset that reduction, leaving the aggregate memd arm 3.4% higher in provider tokens, with one fewer completed answer and one rubric-scored miss. This run does not demonstrate an aggregate token-efficiency improvement. The D-03 timeout and D-05 lineage split limit conclusions about runtime and cross-lineage accuracy; both are visible in the saved artifacts.
