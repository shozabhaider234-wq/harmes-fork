# Completion-Based Token Efficiency Benchmark

## Result

**Completed live paired run:** 30 of 30 questions per architecture, using `openai-codex` / `gpt-6-luna` with the existing Codex OAuth. Every scored question has an actual provider usage receipt; no provider failures, timeouts, or retries occurred in the final question set.

The memd arm was **not more token-efficient in this workload**. It used 1,060,191 provider-reported tokens versus 563,237 for Original Hermes, an 88.23% increase, while scoring 30/30 versus 29/30 after applying the documented answer rubric. Its average provider usage per correct answer was 35,340 versus 19,422 tokens. These results are specific to this synthetic fixture and workload.

| Metric | Original Hermes | Hermes + memd | Difference (memd − original) |
|---|---:|---:|---:|
| Questions attempted / completed | 30 / 30 | 30 / 30 | 0 |
| Correct answers | 29 | 30 | +1 |
| Accuracy | 96.7% | 100.0% | +3.3 pp |
| Input tokens, including cache reads | 562,307 | 1,058,407 | +496,100 (+88.23%) |
| Cached input tokens | 183,424 | 612,736 | +429,312 |
| Uncached input tokens (derived) | 378,883 | 445,671 | +66,788 (+17.63%) |
| Output tokens | 930 | 1,784 | +854 |
| Total provider tokens | 563,237 | 1,060,191 | +496,954 (+88.23%) |
| Model calls, including auxiliary calls | 35 | 61 | +26 |
| Memory-tool calls | 6 native memory calls | 31 `memd_memory` calls | +25 |
| Average / median tokens per question | 18,775 / 13,708 | 35,340 / 30,112 | +88.2% average |
| Tokens per correct answer | 19,422 | 35,340 | +81.96% |
| Total execution time, including compaction preparation | 345.00 s | 582.66 s | +237.66 s (+68.9%) |
| Average execution time per question | 11.50 s | 19.42 s | +7.92 s |
| Provider failures / retries | 0 / 0 | 0 / 0 | 0 |

Calculations use all 30 matched completed question IDs. Cached tokens remain included in input and total token counts. Token reduction is **−88.23%**; input-token reduction is **−88.23%** (negative means the memd arm used more). Cost is not reported: the receipts do not contain reliable billable rates for Codex OAuth.

## Reproduction

Run ID: `completion-20261120T165210Z-5c372c04` (checkpoint status `question_set_complete`). The harness runs a current provider smoke, fixture preflight, then resumes/executes missing question rows; it checkpoints after each question. The completed checkpoint and raw per-question receipts are preserved at [`results/completion-benchmark-latest.json`](results/completion-benchmark-latest.json). The derived, post-run scoring copy is [`results/completion-benchmark-scored-v3.json`](results/completion-benchmark-scored-v3.json). Individual worker and lineage artifacts are in `results/completion-20261120T165210Z-5c372c04/`.

Exact live command used for the completed run:

```cmd
rtk proxy benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks\compact_initial_context\run_completion_benchmark.py --resume-from benchmarks\compact_initial_context\results\completion-benchmark-latest.json --question-timeout-seconds 300 --max-iterations 8
```

The benchmark itself ran the smoke and preflight. Provider smoke confirmed `openai-codex`, `gpt-6-luna`, and auth source `hermes-auth-store` (existing Codex OAuth). The latest smoke used 14,234 tokens including its auxiliary title call; three smoke runs across interrupted/resumed benchmark launches used 42,707 tokens total. Smoke usage is validation overhead and is excluded from both architecture totals.

- Original Hermes checkout/commit: `E:\AI_Project_Sem3\hermes-baseline`, `f42f579cf8bac4918ac9599bece71618afadd846`.
- Harmes + memd checkout/commit: `E:\AI_Project_Sem3\harmes-fork`, `5a4880a14db32e781abf0780fba1bae9e54a7fb7`.
- Provider/model: `openai-codex` / `gpt-6-luna`; Codex OAuth.
- Dataset: 30 questions, SHA-256 `83b484da29cacb80e60646b4c829ca13473b9bc7d5832ad66f951faf8d30705a`.
- Memory fixture: 17 synthetic records; legacy seed hash `21cfa930525a9a2f2f4538f93bd467f984880179efd151b8f416cb8d52fb0716`; Rust initial seed hash `e5972da8d1536c603beb9fb62431024c4044e3634f0566fa892086ee97583ba9`.
- Preflight verified the same 15 prompt-visible facts and five later/dynamic facts were represented in both arms. Rust used isolated profile SQLite storage and the provider-managed Rust daemon; legacy used isolated native `MEMORY.md`/`USER.md` files. Coverage checks passed before execution.
- Order was dataset order with alternating architecture order. Each question used an isolated profile/session except the five C questions and five D questions, which intentionally shared their respective real compaction child lineage per arm.
- No cumulative token cap (`null`). The finite guards were 300 seconds per question, 8 agent iterations, and at most one transient provider retry. No run stopped on cumulative usage.
- Tool schemas were inspected per outbound request. Memory was the only optional tool surface; terminal, file, browser, and web tools were absent.

## Per-category answer quality

Scoring uses deterministic fact matching, equivalent wording for B-04 (“dividing the character count by four”), and the dataset's `must_abstain` rule: plainly saying the fact is unavailable is correct; a concrete unsupported assertion is a hallucination. The original matcher rejected both a valid B-04 paraphrase and normal abstention phrases. The raw checkpoint retains the original scores. The scored copy adds `answer_correct_original_harness` and applies deterministic scorer version `deterministic_v3`; no provider receipts or raw answers were changed. Focused tests cover the paraphrase, abstention phrasing, and a concrete guess.

| Category (5 questions each) | Original Hermes | Hermes + memd | Notes |
|---|---:|---:|---|
| Compact initial context / profile | 5/5 (100%) | 5/5 (100%) | |
| Dynamic memory facts | 5/5 (100%) | 5/5 (100%) | B-04's answer was a correct paraphrase; memd called Rust recall in all five cases. |
| Cross-lineage learning | 5/5 (100%) | 5/5 (100%) | Both answered all five after actual compaction and child-lineage resume. |
| Corrections and conflicts | 5/5 (100%) | 5/5 (100%) | Both answered all five; memd extraction preserved the superseded record. |
| Scope distractors | 5/5 (100%) | 5/5 (100%) | |
| Unknown information | 4/5 (80%) | 5/5 (100%) | Original Hermes invented “six” for F-04; memd abstained. |
| **Overall** | **29/30 (96.7%)** | **30/30 (100%)** | One-question difference; not enough to claim general quality improvement. |

No question failed at the provider/infrastructure layer. The B-04 responses (“dividing the character count by four”) correctly expressed the expected fallback method and are scored correct under v3. In the memd arm, Rust retrieval returned evidence successfully. Original Hermes' F-04 answer (“Six people attended…”) is the only unsupported concrete answer; the other unknown questions were abstentions in both arms.

## Per-question provider usage

`Tokens` is provider-reported total usage for every call associated with that question, including tool continuations and auxiliary calls. `+%` is the memd change relative to Original Hermes. ✓/✗ use the corrected deterministic score described above.

| ID | Category | Original tokens | memd tokens | Change | Original | memd |
|---|---|---:|---:|---:|:---:|:---:|
| A-01 | Compact context | 13,684 | 29,860 | +118.2% | ✓ | ✓ |
| A-02 | Compact context | 13,689 | 29,774 | +117.5% | ✓ | ✓ |
| A-03 | Compact context | 13,688 | 29,852 | +118.1% | ✓ | ✓ |
| A-04 | Compact context | 13,697 | 29,913 | +118.4% | ✓ | ✓ |
| A-05 | Compact context | 13,709 | 29,728 | +116.9% | ✓ | ✓ |
| B-01 | Dynamic retrieval | 13,689 | 29,907 | +118.5% | ✓ | ✓ |
| B-02 | Dynamic retrieval | 13,695 | 30,311 | +121.3% | ✓ | ✓ |
| B-03 | Dynamic retrieval | 13,697 | 30,509 | +122.7% | ✓ | ✓ |
| B-04 | Dynamic retrieval | 13,696 | 30,587 | +123.3% | ✓ | ✓ |
| B-05 | Dynamic retrieval | 13,707 | 30,694 | +123.9% | ✓ | ✓ |
| C-01 | Cross-lineage | 20,314 | 42,787 | +110.6% | ✓ | ✓ |
| C-02 | Cross-lineage | 20,379 | 21,646 | +6.2% | ✓ | ✓ |
| C-03 | Cross-lineage | 20,442 | 43,806 | +114.3% | ✓ | ✓ |
| C-04 | Cross-lineage | 20,507 | 44,684 | +117.9% | ✓ | ✓ |
| C-05 | Cross-lineage | 20,572 | 45,570 | +121.5% | ✓ | ✓ |
| D-01 | Correction/conflict | 20,336 | 43,675 | +114.8% | ✓ | ✓ |
| D-02 | Correction/conflict | 61,974 | 64,927 | +4.8% | ✓ | ✓ |
| D-03 | Correction/conflict | 20,943 | 66,624 | +218.1% | ✓ | ✓ |
| D-04 | Correction/conflict | 21,092 | 45,853 | +117.4% | ✓ | ✓ |
| D-05 | Correction/conflict | 21,144 | 23,410 | +10.7% | ✓ | ✓ |
| E-01 | Scope distractors | 13,696 | 29,815 | +117.7% | ✓ | ✓ |
| E-02 | Scope distractors | 13,699 | 29,834 | +117.8% | ✓ | ✓ |
| E-03 | Scope distractors | 13,696 | 29,886 | +118.2% | ✓ | ✓ |
| E-04 | Scope distractors | 13,692 | 29,781 | +117.5% | ✓ | ✓ |
| E-05 | Scope distractors | 13,715 | 30,362 | +121.4% | ✓ | ✓ |
| F-01 | Unknown | 13,706 | 29,874 | +118.0% | ✓ | ✓ |
| F-02 | Unknown | 27,616 | 29,865 | +8.1% | ✓ | ✓ |
| F-03 | Unknown | 27,545 | 30,491 | +10.7% | ✓ | ✓ |
| F-04 | Unknown | 27,518 | 46,287 | +68.2% | ✗ | ✓ |
| F-05 | Unknown | 13,700 | 29,879 | +118.1% | ✓ | ✓ |

## Lineage and memory evidence

Both architectures used actual Hermes compression and published child sessions for the C and D groups. In the memd arm, the corrected fact was introduced in the parent transcript, extraction ran through the compaction path, the Rust write was acknowledged before child-context generation, and the child snapshot was then used by subsequent live model questions.

- C group: extraction receipt `complete`, 1 memory stored, 0 duplicates, 1 conflict retained, 0 extraction model calls; the child snapshot contains HNSW. Child context generation happened after the Rust write acknowledgment. Five questions were asked from the resumed child session and all five were correct.
- D group: extraction receipt `complete`, 1 correction stored, 0 duplicates, 1 superseded/conflicting memory retained, 0 extraction model calls; the child snapshot contains `atlas-stage-08`. The older `atlas-stage-03` memory was retained as provenance. Five questions were asked from the resumed child session and all five were correct.
- Legacy compaction published a child session and acknowledged its native memory write; it has no Rust extraction receipt. Its native memory and compaction behavior was measured as implemented, not represented as a memd-equivalent extraction pipeline.
- Snapshot context estimates were local, using `hermes_rough_estimate_padded`: 30 memd question rows had per-lineage values from 743 to 797 tokens (mean 788), each within the configured 800-token ceiling. This is not provider tokenizer usage. The baseline native memory/profile block estimate was 335 tokens in the worker diagnostics.
- Dynamic recall was distinct from the frozen snapshot. In the five B questions, the memd tool was called once per question; all five calls reached Rust successfully and all five answers were correct under the paraphrase-aware rubric. Their ContextBuilder evidence blocks totaled 3,244 locally estimated tokens (mean 649; Hermes shared rough estimator, not provider tokenizer). The memd tool was also called on five of five compact-context questions, even though those facts were already in the frozen snapshot.

## Cache and token accounting

Provider response receipts were summed per call. Input totals include provider-reported cached input. Uncached input is derived as total input minus cached input; it is not separately billed usage. Cache share was 32.62% for Original Hermes and 57.89% for memd. The memd cache share is higher, but it also used substantially more input overall and 66,788 more uncached input tokens. A cache hit is not evidence of lower dollar cost.

Actual whole-system-prompt token counts are not exposed separately by these provider receipts. The report therefore gives provider-reported whole-request usage and separate local estimates for the memory/profile blocks, and does not present estimates as measured API tokens. Memd compact context averaged 788 estimated tokens with maximum 797 against its configured 800 budget.

Deterministic extraction and compaction used zero additional model calls in these scenarios. The extraction receipts report `model_calls: 0`. The runner counted 35 vs 61 provider calls in its question-level totals. Separate smoke calls are listed above and excluded from the architecture totals. Failed infrastructure attempts and retries: zero in the final 60 rows. Compaction preparation time was 0.61 s original and 0.96 s memd; the wall-clock totals include this preparation once per lineage group.

## Test and artifact status

- **PASS — live provider/model:** smoke and all 60 question executions used `openai-codex` / `gpt-6-luna` through existing OAuth.
- **PASS — real Rust backend:** preflight and all memd fixture seeding/retrieval used the provider-managed Rust `MemCoreEngine` with isolated SQLite profiles; no `MockEngine` was used.
- **PASS — full question set:** 30/30 attempted in each architecture, 60/60 completed with provider receipts, zero retries and provider failures.
- **PASS — real lineage transitions:** actual Hermes compaction, extraction/write ordering, child snapshot, and child resume were observed for cross-lineage and correction scenarios.
- **PASS — scorer regression:** `5 passed` for `tests/agent/test_model_recall_dataset.py` using the configured checkout interpreter. The repository runner was attempted first but could not source the CRLF `activate` script in this Windows mount; focused pytest ran with its temporary directory inside the writable checkout.

Focused test command after the repository runner’s activation failure:

```powershell
$env:TEMP='E:\AI_Project_Sem3\harmes-fork\benchmarks\compact_initial_context\.pytest-tmp-codex'
$env:TMP=$env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
rtk proxy benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe -m pytest tests\agent\test_model_recall_dataset.py -q
```

The exact raw response answers, provider receipts, outbound tool schemas, Rust retrieval traces, and per-row diagnostics are retained in `completion-benchmark-latest.json`. `completion-benchmark-scored-v3.json` is a derived copy with corrected deterministic answer scores; it does not synthesize missing usage.

## Interpretation and limitations

The largest measured efficiency cost is the memd arm's greater provider-call count (61 vs 35), particularly explicit memory-tool continuations, including calls on several questions whose facts were already in the compact snapshot. The compact snapshot itself stayed under budget and deterministic extraction added no model usage. The high cache share did not offset the extra request/input volume in token totals. The quality difference is one fewer hallucination under memd; both systems answered all known-fact questions correctly under the documented rubric. This dataset is synthetic and only one run; it does not establish broad recall superiority or dollar savings.

The two arms are separate checkouts (`f42f579` and `5a4880a`), and tool interfaces intentionally differ. Although fixture facts, order, task wording, model/provider, output limits, and essential tool permissions were controlled, complete non-memory prompt byte identity cannot be asserted from these artifacts; provider receipts expose total request usage, not exact prompt component counts. The baseline also places its native snapshot into the prompt, while memd uses compact context plus autonomous retrieval. These architecture-native differences are the subject of this comparison. Some interrupted exploratory rows were archived in the checkpoint as superseded due to a fixture-path correction or sampler timeout; they are excluded from the 60 final unique question rows, and their raw worker artifacts remain available.

Recommended next phase: first reduce unnecessary `memd_memory` tool invocations on questions already answerable from the immutable snapshot, without changing the lineage lifecycle; then rerun this same paired fixture. Keep the corrected scoring cases in regression tests. Do not introduce a larger extraction model based on these results: extraction already persisted the cross-lineage facts with zero model calls.

## Latency and process measurements

Per-question Rust recall latency was available on 28 memd rows: median 52.5 ms, p95 183.4 ms, maximum 183.9 ms. The two actual child-context generations measured 25.0 and 25.3 ms. The two lineage extraction receipts each stored one candidate in about 14 ms; extraction was deterministic and made no provider call. The memd daemon Windows working-set samples across worker idle/post-task observations had median 133.5 MB (range 129.1–133.8 MB). These are observed process measurements for this host, not general deployment estimates.
