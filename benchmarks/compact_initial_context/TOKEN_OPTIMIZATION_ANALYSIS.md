# Hermes + memd Token Optimization Analysis

**Scope.** Offline analysis of run `completion-20261120T165210Z-5c372c04`, the latest checkpoint and v3 scoring copy, benchmark documentation, current source, and available worker artifacts. No provider calls were made. Raw results, the dataset, Rust engine, compact-context budget, and Team B learning work were not changed.

## A. Root-cause analysis

The measured gap is **496,954 provider tokens** (1,060,191 vs 563,237; +88.23%). The largest measured cause is provider-call count: 61 vs 35, averaging 17,380 vs 16,092 tokens per request. At the memd mean, 26 extra calls correspond to approximately **451,880 tokens (91% of the gap)**. This is a decomposition estimate, not a causal measurement; request sizes vary by question and turn. The remaining gap after this estimate is about 45,074 tokens.

The memd rows show 30 first calls plus 31 calls after tool results. The 31 memory-tool invocations all have a subsequent provider call in the per-call usage ledger. Five A-series retrievals are confirmed unnecessary. Other calls include useful retrievals, possibly stale snapshot checks, two failed session-inspection actions, and one question with a second successful recall whose query equivalence cannot be checked.

Mean input per provider call is higher for memd: 1,058,407 / 61 = **17,351 input tokens**, versus 562,307 / 35 = **16,066** (+8%). Provider receipts do not expose token counts by system prompt, schema, history, or tool result. Retained worker instrumentation does expose character counts for request `instructions`: in sampled D rows memd is +1,284 chars over original; in sampled F rows +1,458 chars. Dividing by four gives roughly 321–365 estimated tokens more instruction text per request in those sampled categories, but this is not a provider-token measurement and does not cover all 30 questions. ContextBuilder blocks are locally estimated at 265–874 tokens; A-series blocks are 273–285 each. Both instruction and result context contribute to larger calls, but cannot account for the added call count.

| Measure | Original | memd | Difference |
|---|---:|---:|---:|
| Provider calls | 35 | 61 | +26 |
| Input tokens, including cache reads | 562,307 | 1,058,407 | +496,100 |
| Uncached input tokens | 378,883 | 445,671 | +66,788 |
| Cached input tokens | 183,424 | 612,736 | +429,312 |
| Output tokens | 930 | 1,784 | +854 |
| Mean total tokens per call | 16,092 | 17,380 | +8.0% |
| Memory calls | 6 native | 31 memd | +25 |

**Trace limits.** Receipts reconcile per-call, row and aggregate usage; cached input is included once. Worker artifacts are retained for 13 of 60 executions (the output directory is present), not every row. Those diagnostics add instruction-character counts, retrieved IDs/counts, ContextBuilder estimates and a formatted-result character count, but omit assistant tool arguments (the actual query) and result text. Therefore exact query/result text and all 61 model-visible request bodies cannot be reconstructed. In retained traces, instruction length stays constant across calls within a question; the input grows after tool results are appended. Example sampled instruction lengths: original D rows 17,465 chars and memd D rows 18,749 (+1,284); original F rows 53,571 and memd F rows 55,029 (+1,458). These are character counts, not provider token counts, and apply only to retained categories. They establish some larger instruction payload in memd, but cannot explain all requests. No retry, extraction model call, or compaction model overhead appears in final rows; extraction receipts report zero model calls. Compaction preparation is included in elapsed time, not provider usage.

No duplicate compact-memory injection was found. `agent/system_prompt.py::_memory_parts` returns early when compact initial context is active, so the separate core profile block is suppressed. The compact snapshot is assembled once by `_compact_initial_context_part`; later retrieval results remain as ordinary tool-result messages in conversation history. That is expected context growth, not evidence of duplicate injection. The observed cache shares are 57.89% memd and 32.62% original; cache reads are already included in input/total tokens and do not represent duplicated receipts.

## B. Per-question analysis

The exact questions are in `model_recall_dataset.json`. Call-token values below are provider-reported totals in request order. For two-call rows, call 1 is the initial model call (answer or tool request), and call 2 follows the tool result. For three-call rows, call 2 requests another tool and call 3 follows its result. Query strings/result text were not saved; tool operation, outcome and returned record count are shown where present.

| ID | Total tokens | Calls | memd calls | Tool events (operation: outcome, records) | Expected fact in compact context | Per-call tokens |
|---|---:|---:|---:|---|:---:|---|
| A-01 | 29,860 | 2 | 1 | recall: success, 3 | yes | 14,743; 15,117 |
| A-02 | 29,774 | 2 | 1 | recall: success, 3 | yes | 14,714; 15,060 |
| A-03 | 29,852 | 2 | 1 | recall: success, 3 | yes | 14,746; 15,106 |
| A-04 | 29,913 | 2 | 1 | recall: success, 3 | yes | 14,772; 15,141 |
| A-05 | 29,728 | 2 | 1 | recall: success, 3 | yes | 14,692; 15,036 |
| B-01 | 29,907 | 2 | 1 | recall: success, 3 | no | 14,763; 15,144 |
| B-02 | 30,311 | 2 | 1 | recall: success, 8 | no | 14,719; 15,592 |
| B-03 | 30,509 | 2 | 1 | recall: success, 8 | no | 14,793; 15,716 |
| B-04 | 30,587 | 2 | 1 | recall: success, 8 | no | 14,820; 15,767 |
| B-05 | 30,694 | 2 | 1 | recall: success, 10 | no | 14,782; 15,912 |
| C-01 | 42,787 | 2 | 1 | recall: success, 3 | yes | 21,216; 21,571 |
| C-02 | 21,646 | 1 | 0 | — | yes | 21,646 |
| C-03 | 43,806 | 2 | 1 | recall: success, 3 | yes | 21,730; 22,076 |
| C-04 | 44,684 | 2 | 1 | recall: success, 3 | yes | 22,158; 22,526 |
| C-05 | 45,570 | 2 | 1 | recall: success, 3 | yes | 22,608; 22,962 |
| D-01 | 43,675 | 2 | 1 | recall: success, 8 | no | 21,376; 22,299 |
| D-02 | 64,927 | 3 | 2 | recall: success, 3; history: failure | yes | 21,375; 21,750; 21,802 |
| D-03 | 66,624 | 3 | 2 | recall: success, 3; source: failure | no | 21,903; 22,328; 22,393 |
| D-04 | 45,853 | 2 | 1 | recall: success, 7 | no | 22,495; 23,358 |
| D-05 | 23,410 | 1 | 0 | — | no | 23,410 |
| E-01 | 29,815 | 2 | 1 | recall: success, 3 | yes | 14,728; 15,087 |
| E-02 | 29,834 | 2 | 1 | recall: success, 3 | no | 14,744; 15,090 |
| E-03 | 29,886 | 2 | 1 | recall: success, 3 | yes | 14,759; 15,127 |
| E-04 | 29,781 | 2 | 1 | recall: success, 3 | no | 14,717; 15,064 |
| E-05 | 30,362 | 2 | 1 | recall: success, 8 | no | 14,737; 15,625 |
| F-01 | 29,874 | 2 | 1 | recall: success, 3 | no | 14,749; 15,125 |
| F-02 | 29,865 | 2 | 1 | recall: success, 3 | no | 14,749; 15,116 |
| F-03 | 30,491 | 2 | 1 | recall: success, 8 | no | 14,784; 15,707 |
| F-04 | 46,287 | 3 | 2 | recall: success, 3; recall: success, 10 | no | 14,785; 15,178; 16,324 |
| F-05 | 29,879 | 2 | 1 | recall: success, 3 | no | 14,757; 15,122 |

There are 23 two-call questions, two one-call questions, and five three-call questions. The three-call rows are D-02 (recall then failed history), D-03 (recall then failed source), and F-04 (two successful recalls). C-02 and D-05 answered without memory calls. Highest totals are D-03 (66,624), D-02 (64,927), F-04 (46,287), D-04 (45,853), and C-05 (45,570). C/D lineage prompts start around 21–23k input tokens before retrieval-result growth, compared with about 14.7k for most A/B/E/F questions. This points to history/context size, not extraction calls, for those high outliers.

**Call classification.** Of 61 calls, 30 are the first call for a question; 28 of those request at least one memory operation, including the five unnecessary A-series recalls. The 31 other calls are responses after tool results. Five of these continuations are confirmed avoidable (A-01–A-05). The other 26 continuations follow a memory operation that is not confirmed redundant: 23 other successful recall operations, two failed `history`/`source` operations, and F-04's second successful recall (possible duplicate, query unavailable). Treat the two failed operations and second F-04 recall as **unknown/potentially avoidable**, not established savings. No model call is attributed to compaction/extraction, retry, or a provider failure.

## C. Redundant retrieval findings

The dataset marks A-01–A-05 `retrieval_required:false`; each row also records `compact_initial_context.expected_fact_present:true`. Every answer was correct. Each first call requested recall, Rust returned three records, and the follow-up answered. **Five of 31 memory calls are confirmed unnecessary.**

| ID | Fact already in visible compact snapshot | Correct answer | Retrieval evidence |
|---|---|---|---|
| A-01 | Borealis stable code = 731904 | 731904 | 3 records; 283 estimated tokens |
| A-02 | Atlas metadata database = SQLite | SQLite | 3 records; 273 estimated tokens |
| A-03 | Atlas vector index = HNSW | HNSW | 3 records; 273 estimated tokens |
| A-04 | Quiet-hours notification cap = 17 devices per wave | 17 devices per wave | 3 records; 285 estimated tokens |
| A-05 | Archive export format = NDJSON | NDJSON | 3 records; 278 estimated tokens |

The memd tool description in `memd/clients/python/hermes_bridge.py` already says to search only for facts missing from conversation/core profile, check supplied context, and avoid repeat recall. `pilot_agent_worker.py::contains_expected_facts(snapshot_text, expected_answer)` checks the actual serialized snapshot text, and the final row records the result; all five A rows report true. Thus the relevant fact was actually in the model-visible snapshot. The compact block is framed as “untrusted memory evidence” in `memd/clients/python/initial_context.py`; this is a safety boundary but does not explicitly tell the model to treat its facts as usable answer evidence. The trace does not show an instruction to search aggressively; it shows policy wording that does not name the frozen snapshot and a model that still chose retrieval. The worker artifacts do not preserve the A-series assistant arguments or full prompts, so the specific internal rationale for each choice is unknown.

The blanket policy “if the current model-visible context contains sufficient, reliable information, answer directly” needs a freshness condition. The compact context is frozen per lineage, while newer Rust memories can exist. Safer: answer from the snapshot when it directly contains the requested evidence and the question is not freshness-, conflict-, ambiguity-, or provenance-sensitive; retrieve for missing evidence and for “latest/current/changed” or source/history requests. Since freshness is not currently reflected in the frozen block, treat such requests as lookup-required.

Other suspected calls are not confirmed redundant:

- F-04 made two successful recalls (3 then 10 records). The second could be a broadened search, but missing query strings prevent determining whether it duplicated the first.
- D-02/D-03 made failed `history`/`source` calls after a successful recall. They may be avoidable attempts to satisfy provenance/history wording, but arguments and failure text are absent.
- D-01, D-04, unknown questions and scope questions may need current-state, conflict, provenance or absence verification. Do not call them redundant merely because a fact-presence flag is true/false.

## D. Proposed optimizations (not implemented)

| Rank | Proposed change and files | Expected benefit | Risk / complexity | Validation |
|---|---|---|---|---|
| 1 | Explicitly name compact snapshot evidence in `memd/clients/python/hermes_bridge.py` guidance and `agent/system_prompt.py`, with freshness/conflict exceptions. | The five confirmed continuations consumed roughly 75k observed tokens in aggregate. This is an upper-bound proxy, not guaranteed savings: direct-answer alternatives still require a provider request and would have different input/output. High confidence in five unnecessary calls; medium-low confidence in exact token savings. | Low complexity; stale answers are the key risk. | Policy boundary tests and a same-dataset paired rerun with answer quality tracked. |
| 2 | Improve fact clarity/selection in `agent/compact_initial_context.py` and `memd/clients/python/initial_context.py`, using compact identifiers/provenance/freshness only where they add value. | Could raise snapshot utilization within existing 800-token limit; several C rows already show it can support answers without retrieval. Savings not measurable from current run. | Medium; formatting/token packing can hide evidence or displace facts. | Snapshot selection tests and real Rust lineage E2E, including cross-lineage persistence and A→B→A profile checks. |
| 3 | Inspect result formatting in `memd/clients/python/context_builder.py` and its call sites; reduce redundant/irrelevant payload while preserving conflict and provenance records. | Completion benchmark documentation reports 3,244 estimated tokens for the five B retrieval results; row-level `memory_context_tokens` sum to 11,826 across all 30 questions. Potential savings are limited to result text repeated in later requests; provider-token savings are unmeasured. | Medium/high accuracy risk if top-k or threshold suppresses conflicting or negative evidence. | Offline tests for scope, conflict, provenance and unknown facts, then same benchmark. |
| 4 | Extend `benchmarks/compact_initial_context/run_completion_benchmark.py` diagnostics with action/query, result IDs/count/estimated size, snapshot hash, and prompt hash/length. | No direct token savings; makes the next attribution defensible. | Low/medium; avoid logging memory text in general runs. | Receipt reconciliation and redaction tests. |
| 5 | Add result caching/deduplication only with profile/namespace and memory-generation key; invalidate after writes and compaction extraction. | May reduce Rust lookup time. It does not save an LLM continuation unless it also prevents an unnecessary repeated tool request. F-04 is unconfirmed. | Medium; stale cached results can break correction persistence. | A→B→A invalidation and correction tests. |
| 6 | Change lifecycle to combine retrieval and final answer. | Current tool protocol requires a follow-up model call after tool results. The evidence does not show a safe bypass. Two failed inspection tool calls and F-04's second recall may each have an avoidable continuation, but remain unverified. | High risk to tool semantics and evidence use. | Only after obtaining raw call arguments/results; then compare answer quality and calls. |

The dynamic schema is roughly 130 words plus parameters and is sent with tool-enabled requests. It is a possible small per-call contributor, not the primary measured cause. Exact tool-schema token costs are unavailable. Compaction is the documented system-prompt rebuild boundary; no unexpected prompt changes were demonstrated from this per-question dataset.

## E. Prioritized implementation plan

1. Preserve query/action and result-size diagnostics in the next benchmark artifact; do not log full memory text by default.
2. Add freshness-aware guidance that explicitly recognizes the snapshot and keeps retrieval for current, changed, conflicting, incomplete and provenance requests.
3. Improve compact-fact presentation only after checking selection evidence; keep the 800-token budget unchanged.
4. Tune retrieval packaging conservatively after capturing result-level evidence; preserve superseded records and source links.
5. Consider deduplication only with memory-generation invalidation. Rust lookup caching alone will not remove provider calls.
6. Rerun the paired benchmark after each isolated change so gains and accuracy effects remain attributable.

## F. Benchmark plan

Use the same 30 question IDs and dataset hash, fixture records and isolated databases, provider/model/auth, baseline/fork commits, alternating order, timeouts/iteration limits, and `deterministic_v3` scorer. Write a new run-id artifact; preserve all existing raw and scored files. Reconcile per-call receipts with row/aggregate totals; include cached input once; exclude smoke usage; report retries, compaction receipts and memory tool events. Compare paired IDs, correctness, calls, cached/uncached/input/output/total tokens, retrieval result sizes and elapsed time. Run offline tests separately; only start the next live benchmark when explicitly authorized.

## Methodology assessment

This is a useful controlled end-to-end comparison: identical question wording, provider/model, max iterations, no final retries/failures, and reconciled provider usage. The harness says only memory tools were optional; terminal/file/browser/web tools were absent. Preflight reports the same 15 initial and five later facts represented across arms. However, it is **not a byte-identical prompt/schema experiment**: original uses native MEMORY/USER prompt state and six native memory calls, while memd uses the frozen 800-token snapshot, a different `memd_memory` schema, and Rust retrieval. Initial presentation and freshness semantics differ by design. It is fair for comparing these implemented architectures on this synthetic workload, not a clean causal estimate of Rust-memory overhead. No double-counted receipts, smoke usage, retries, or compaction model calls were found. Prompt component sizes are not measured, so the +8% mean-call-size increase cannot be attributed more precisely.

## Findings summary

- **Primary cause:** 26 additional provider calls, mostly retrieve-then-answer continuations; mean input per call is also 8% higher.
- **Confirmed unnecessary memory calls:** 5 of 31 (A-01 through A-05).
- **Confirmed avoidable model calls:** 5 of 61, the post-retrieval continuation calls for those questions. Those five observed continuation receipts total **75,460 tokens**. The initial model calls remain necessary to produce a direct answer; 75,460 is an upper-bound proxy, not an exact counterfactual savings figure.
- **Compact context:** accurate and within budget (mean 788 local estimated tokens), but not consistently used. Presence does not prove freshness.
- **Duplication/verbosity:** no duplicate compact/profile injection found. Tool results add some context; exact provider-token attribution is unavailable. Large totals mostly track extra calls and longer C/D histories.
- **Top next optimizations:** freshness-aware snapshot guidance; clearer evidence-aware compact facts; conservative retrieval-result compression after improving trace capture.
