# Memory ingestion token diagnosis

Question: with the corrected architecture the fresh held-out run showed ~78% more ingestion tokens than original Hermes (reported as 14.3 M vs 8.0 M) although the earlier memory experiments showed a 22.7% retrieval and an 18% memory-writing token reduction. Analysis only: the architecture was not modified, the full benchmark stays paused, and no new live runs were needed (section 8 explains why). Scripts: `benchmarks/memory_architecture/rca/ingestion_breakdown.py`, `ingestion_diagnosis.py` (outputs `ingestion_breakdown_fx2.txt`, `ingestion_diagnosis.txt`).

## 1. Summary

1. **The ingestion figures in the previous report were double counted** by my summary script (it added each history's per-session rows *and* the cumulative `ingest-final` row). Correct values for the Y1–Y4 run (8 ingestions per arm): **original 4.09 M, ours 7.23 M tokens (+76.7%)**, not 8.0 M / 14.3 M. The relative gap is almost the same (+77% vs +78.8%), so the concern stands; but all-in tokens per success is **602 k (original) vs 444 k (ours), −26%**, not −17%. Fixed in `memory-retrieval-fixes.md` with a correction note.
2. The extra **3.14 M ingestion tokens** come from, exactly: memory reviews **2.13 M (68%)**, extra main-agent rounds **0.84 M (27%)**, procedural learning **0.17 M (5%)** (0.110 M trajectory evaluator + 0.058 M outcome detection). Compression, native skill generation, validation and session-end *summaries* contribute zero; title generation is equal in both arms.
3. **The earlier −18% and the current +77% measure different things on different workloads, so they are not contradictory** (section 2): the earlier workloads were 20-turn conversations in one process in which original Hermes' *main model* saved memories itself (214 memory-tool calls in 24 runs, i.e. a big cost the architecture removed); the held-out ingestion sessions are one-message "notes dump" processes in which original Hermes saves **nothing** (3 memory calls in 104 sessions), so the review is pure added cost, and five-message batching never engages.
4. The review mechanism works as designed (1 model call per job; no duplicate jobs; no growth with session count) but is expensive here because each review (a) happens **once per session** (0.91 per session, the "bg1" regime that the earlier section 31 found most expensive), and (b) re-sends the **full system prompt and 23-tool schema (~17.7 k tokens, 83% of its input)** for prompt-cache parity. 30 of 95 reviews (32%) were no-ops that cost 0.63 M tokens.
5. All intended optimizations are active (section 3); no implemented-but-unmerged optimization was found other than the history-search branch already integrated. Two configuration/runtime notes: the in-process review scheduler errors at every session end under `hermes chat -q` (jobs still run in the exit drain), and batching/periodic triggers cannot fire for one-message processes.

## 2. Reconciliation of the earlier and current results

| | Earlier "−18% memory writing" (report §34.3, arm D vs A) | Earlier "−22.7% / −23% retrieval" | **Current held-out ingestion (Y1–Y4)** |
|---|---|---|---|
| What was measured | total tokens (main + review) of 12 scripted conversations × 2 reps, one fresh profile each | question-time tokens only, memory pre-seeded; §26: List+prefetch vs the fork's built-in memory, 48 questions, −23% total; `final/final-stats.txt`: "visible fresh A,E" subset, 10 questions, input tokens −22.7% (CI −48.2…+20.3, not significant) | ingestion of 8 histories × 9–18 sessions, one `hermes chat -q` process per session, reviews/learning drained at exit |
| Baseline | upstream original Hermes `f42f579cf8` | the fork with its built-in (original-style) memory, not upstream | pinned original Hermes (same pin as §34) |
| Workload | 20 short turns per conversation (≈ 7 k tokens/message incl. context); **A's main model saved memories itself: 214 memory-tool calls / 24 runs** | one question at a time | 1 message per process; messages are 1.2 k-token notes dumps/statements; **A: 3 `memory` calls / 104 sessions** |
| Review cadence | every 5 messages: 86 jobs for ~480 messages (**0.18 per message**) | – | session-end only: 95 reviews for 104 messages (**0.91 per message**) |
| Prompt + tool schema per call | ≈ 4.4 k tokens (smaller toolset in that harness) | ≈ 5 k | **≈ 17.7 k tokens** (default 23 tools); review call 6.1 k then, 21.4 k now |
| Procedural learning | **off** | off/separate | **on** (trajectory learning, defaults) |
| Counted | main + review tokens incl. cached; reviews finished before scoring | question phase only | main + review + learning + aux, all processes incl. exit drain |
| Config | `review_stop: single`, `review_reconcile: llm`, nudge 5 (same as now) | prefetch/list settings | same memory config **plus** learning, compact snapshot, single-tool surface |

Where the −18% came from: arm A made 627 main-model calls (214 of them memory-tool saves) against 437 for arm D (−190 calls, −30%); the review (525 k tokens, 6.1 k/call) cost less than the saved rounds. In the held-out ingestion A makes no memory saves, so there is nothing to subtract: B's total is main + review + learning.

**Directly comparable?** No. Both numbers are correct for their workload; the earlier one cannot predict the cost of reviewing one-message sessions in which the baseline does not write memory. The retrieval reductions *are* reproduced at evaluation time: evaluation tokens −13% in total and −50% per success (4.31 M vs 4.94 M; 166 k vs 329 k per success).

## 3. Runtime configuration audit (from actual execution logs)

| Intended feature | Evidence | Verdict |
|---|---|---|
| Background-only memory writing | H3-equivalent store: 264 of 266 records `write_origin: background_review`, 2 explicit; rows: 0 native memory calls, `memd_memory` calls are recalls/lists (71 in 104 sessions) | active |
| Selective review | 92 jobs queued for 104 sessions; 12 sessions queued none; 9–19 `experience_refs` vs 7–15 review jobs per history | active (but statement-rich sessions almost always qualify) |
| Five-turn batching (`nudge_interval: 5`) | sessions are 1–3 messages, so the interval is never reached; **all** reviews are session-end flushes (`CLI cleanup calling memory shutdown`, queued at exit, `claimed_by_shutdown: true`) | configured, **cannot engage in this workload** |
| Single-call LLM reconciliation | 95 `rv_reconcile` requests for 92 jobs = 1.03 calls/job; 3 extra calls = retries; no memory-tool round trips inside reviews | active |
| Unified memory tool | 23-tool surface with `memd_memory`, no native `memory` tool; `single_tool_surface: True` | active |
| Deterministic prefetch | `prefetch_injected` on 78 of 257 main calls | active |
| Compact initial snapshot | `compact_snapshot` on 257/257 main calls, 259–970 tokens | active |
| Incremental memory updates | prefetch carries post-snapshot writes (`updates_since`); no full rebuilds | active |
| Session-end review deduplication | 92 jobs, 0 run twice; sessions with nothing unsaved queue nothing | active |
| Trajectory-learning pre-gating | 69 learning jobs for 104 sessions (34% skipped); 1 model call per job | active, but weak gate |
| Durable scheduling | every job queued durably and executed in the exit drain (92/92) | active; **but** each session end logs `ERROR agent.review_scheduler: Memory review dispatch failed — cannot schedule new futures after interpreter shutdown` (92×) because `-q` exits before the in-process worker pool accepts the job; the durable queue recovers it in the same process's drain. Correct result, noisy and slightly wasteful path |
| Unmerged work | `git branch --no-merged`: `memd/fix-history-search` (already cherry-picked), `codex/b2-memory-subagent` (earlier duplicates of the compact-snapshot commits, present in HEAD), `ci/standard-runners`, `memd/gate-tool-orders` (mailmap only) | nothing relevant is missing |

## 4. Complete ingestion token breakdown (Y1–Y4, both repetitions, per model request from the HTTP tap)

Categories come from the tap's per-request markers and thread names (no grouping of background work). Cached/uncached are the provider's `cached_tokens`. Totals reconcile exactly with the `ingest-final` rows (4,091,258 and 7,228,138).

| Category | A calls | A total | B calls | B total | B−A |
|---|---:|---:|---:|---:|---:|
| Main agent input | 218 | 3,962,360 | 257 | 4,811,483 | +849,123 |
| Main agent output | – | 80,027 | – | 70,709 | −9,318 |
| Memory review (LLM reconcile) input | 0 | 0 | 95 | 2,033,704 | +2,033,704 |
| Memory review output (= extraction + reconciliation, one call) | 0 | 0 | – | 95,122 | +95,122 |
| Procedural learning (trajectory evaluator) | 0 | 0 | 45 | 110,012 | +110,012 |
| Outcome detection / other auxiliary | 0 | 0 | 24 | 57,680 | +57,680 |
| Title generation | 110 | 48,871 | 111 | 49,428 | +557 |
| Validation, native skill generation, context compression, session-end *summaries* | 0 | 0 | 0 | 0 | 0 |
| **Total** | 328 | **4,091,258** | 532 | **7,228,138** | **+3,136,880** |
| of which cached input | | 2,599,424 | | 4,781,824 | +2,182,400 |
| of which uncached input | | 1,410,051 | | 2,269,407 | +859,356 |
| of which output | | 81,783 | | 176,907 | +95,124 |

Attribution of the +3.14 M: review 2.13 M (67.9%) · main-agent +0.84 M (26.8%) · learning 0.110 M (3.5%) · outcome detection 0.058 M (1.8%) · titles 0.001 M. Cached input accounts for 70% of the difference (reviews are 83.8% cached); on the assumed cost weights of the earlier report (uncached + cached/10 + 6×output) the gap is +76% as well, driven by output (+95 k) and uncached input (+0.86 M).

Checkpoint-1 ingestion on the X1–X4 run (no search note, 1 repetition) shows the same shape: A 1.97 M, B 3.27 M (+66%): review 1.02 M, main +0.22 M, learning+aux 0.064 M (`ingestion_breakdown_fx1.txt`).

## 5. Background memory reviews

| Property | Measured |
|---|---|
| Trigger | 92/92 session-end flush at CLI cleanup (selective detector found unsaved statements); none from the 5-message interval or from compression |
| Reviews / sessions / jobs | 95 requests, 104 sessions, 92 jobs, 0 duplicate jobs, 1.03 model calls per job |
| Messages processed | request carries 5 input messages (median) = the session's 1–3 messages + review instruction + stored-entries addendum; nothing from earlier sessions is replayed (earlier facts arrive only as the ≤60 related stored records / ≤4,000 chars) |
| Input size | mean 21.4 k tokens; **83% is the inherited system prompt + 23-tool schema (~17.7 k)**; session content, candidates and instruction ≈ 3.6 k |
| Cached | 83.8% of review input (vs 63.9% for main-agent calls) |
| Growth over a history | none: first third 20.9 k, last third 21.6 k tokens (candidate list is capped) |
| Output | mean 1,001, median 219 tokens; **30 of 95 reviews (32%) produced ≤ 60 tokens (no write)**, costing 0.63 M tokens; the top third of reviews produce 91% of output |
| Useful writes | the store holds 34 of the 106 gold tokens (32%); questions whose gold was fully in the store: 7/7 correct; partially: 4/12; not at all: 13/19 (answered from transcripts through `history`) |
| Duplicate of an earlier review | none (job ids unique; progress marker advances; `review_progress` rows equal jobs) |
| Review seconds | mean 20.7 s, median 9 s per job (runs in the exit drain, i.e. adds wall time to every session) |

Single-call reconciliation is verified (1.03 calls/job). Reviews do not grow with session count. What is expensive is the number of reviews and the size of the prefix each one carries.

## 6. Procedural learning

| Measure | Value |
|---|---|
| Learning evaluator calls | 45 (trajectory) + 24 (outcome detection) = 69, one per learning job |
| Tokens | 110,012 + 57,680 = 167,692 (5.3% of the B−A gap); mean input 2.3 k, mean output 135, never cached |
| Jobs vs sessions | 69 jobs for 104 sessions (the pre-gate skips 34%); periodic (10 turns) never fires, session-end does |
| Outputs | 1 procedure in 8 ingestions; 0 procedures injected into any main call; evaluators returned short JSON (mean 135 tokens) |
| Overlap with the memory review | both evaluate the same session text at the same moment (session end). The learning call is small (2.3 k) because it sends the transcript only, not the agent prefix; the review is 21.4 k |
| Introduced after learning was added | learning is the only part that did not exist in the §34 experiment: ≈ 168 k tokens = 5% of the gap. Removing it would not explain the gap |

## 7. Main-agent overhead (+0.84 M)

| | A | B |
|---|---:|---:|
| Main calls (per session) | 218 (2.10) | 257 (2.47) |
| Input per call, median | 17.2 k | 18.1 k (+0.97 k) |
| Request chars, median | 63.0 k | 66.1 k |
| Tool surface | 23 tools incl. `memory` | 23 tools incl. `memd_memory` (same size) |
| Compact snapshot | – | 259–970 tokens in every call |
| Prefetched memory | – | injected in 78 calls |
| Procedural guidance | – | 0 injected |
| Context compression | 0 | 0 |
| Cached share of input | 65.6% | 63.9% |
| Tool calls | 36 terminal, 24 execute_code, 23 search_files, 3 session_search, 3 memory | 71 `memd_memory`, 36 terminal, 26 execute_code, 11 search_files |

The +39 main-agent rounds are the 71 `memd_memory` calls (the model looks up earlier notes before answering "point out inconsistencies" style messages; original Hermes does that far less, 3 session searches) partly offset by 12 fewer `search_files`. Calls × 18.5 k ≈ +0.72 M; the larger prompt (+0.97 k per call) ≈ +0.12 M. They are productive (the lookups are what let B answer later questions) and not background evaluators. The search note added in checkpoint 2 fires on only 2 of 52 ingestion sessions, so it is not the cause (checkpoint 1 had +6% calls, +11% main tokens).

## 8. Why no live ablation was run

The question was *where the tokens go*; the per-request logs answer it exactly, to the token. A "learning off" arm would only repeat the 168 k measured above, with run-to-run noise (±10% in this benchmark family) larger than the effect. The "settings of the 18% experiment" arm is configuration-identical to the current arm (the earlier experiment used the same `bg5`/`single`/`llm` settings; the differences are workload, prompt size and learning), so there is no distinct configuration to run. Counterfactuals below are therefore computed from the logs, not simulated. A live ablation becomes worthwhile when an optimization is implemented, with memory-retention quality measured by the store-coverage and question-success numbers of section 5.

## 9. Verified causes of the increased consumption

1. **Reviews fire once per session (0.91/message vs 0.18 earlier).** Verified: 95 reviews / 104 single-message sessions, all session-end flushes. (≈ 2.13 M tokens.)
2. **Each review inherits the 17.7 k-token system prompt and tool schema** (4× larger than in the earlier experiment, 83% of every review's input). Verified from request size and the main-agent floor. (≈ 1.7 M of the 2.13 M.)
3. **The baseline writes no memory in this workload**, so the earlier saving (removing the main model's own saves) does not exist here. Verified: 3 vs 214 native memory calls.
4. **B makes more main-loop rounds** (71 `memd_memory` calls). (+0.84 M.)
5. **Procedural learning is on and produced one procedure** (0.17 M; not a main cause).
6. One-third of reviews are no-ops (0.63 M).

Not causes: review input growth, duplicate jobs, multiple model calls per review, compression, skill generation, validation, the search note, context snapshot size.

## 10. Proposed optimizations, ranked by expected impact (not implemented)

Figures are upper bounds from this log; they overlap and are not additive. "Accuracy" states the risk to memory quality and how to check it (store-coverage numbers of section 5, then question success).

| # | Proposal | Expected token impact | Impact on memory accuracy |
|---|---|---|---|
| 1 | **Lean review request**: send only the session text, candidate records and instructions (≈ 4–5 k tokens) instead of inheriting the 17.7 k agent prefix | review total 2.13 M → ≈ 0.5 M (−1.6 M, −51% of the gap). Cached share drops (84% → ~0%), so on a cached-is-cheap cost model uncached input rises ≈ +0.1 M and the *cost-weighted* gain is small; the gain is real for total-token accounting and for providers without prefix caching | none expected (same inputs, same output contract; the review already forbids tool calls). Verify with identical store coverage on a replay |
| 2 | **Batch reviews across sessions** (run when ≥ N pending statements, N sessions, or at idle; the durable queue already exists) | N=3: −1.4 M; N=2: −1.0 M | Medium risk: new facts appear later (snapshot/prefetch of the next session may lack them; `history` still covers transcripts: 13/19 gold-less-store questions were answered that way), and the earlier §31 data show recall −3/26 at bg5/bg8 and weaker event/placement quality. Mitigate by always flushing when the next session starts with a question that needs memory, and by measuring store coverage (currently 34/106) before and after |
| 3 | **Skip no-op reviews with a cheaper pre-gate** (30/95 wrote ≤ 60 tokens; e.g. "dump/task sessions without user statements") | up to −0.63 M | Low if precision is high: only a wrongly skipped review loses facts. Needs an offline precision study against the 95 outcomes first; gate on the session text, never on output |
| 4 | **Cut main-loop memory round trips**: merge recall+history in one call and let prefetch cover the "notes lookup" pattern | −0.2 to −0.4 M of the +0.84 M | Medium: our own retrieval analysis showed under-searching hurts accuracy, so do **not** reduce searching; only combine calls and enlarge each result within the token budget |
| 5 | **Gate learning to sessions with a failure/correction/tool-error signal**, and skip the outcome-detection call when the trajectory evaluator is skipped | −0.10 to −0.15 M | None for facts (learning only affects procedures; 1 procedure, 0 injected so far). Check procedure yield on the learning suite |
| 6 | **Stop the in-process scheduler attempt for `-q`/exiting processes** (queue directly for the exit drain) | tokens ≈ 0; removes 92 error traces and a wasted round trip | none |
| 7 | **Cache alignment**: main calls are only 64% cached in both arms; review prefix is 84% cached | small; provider-side | none |

Suggested order: 1 and 3 first (accuracy-neutral by construction), then 5 and 6, then 2 with a coverage guard, 4 last. Combined expectation if 1, 3 and 5 are done: ingestion 7.23 M → ≈ 5.0–5.4 M (+22–32% over original instead of +77%) with the same store coverage, On today's numbers the raw-token break-even against original Hermes is about 25 questions per history (extra ingestion 392 k per history ÷ 16 k saved per question); the higher success rate already makes all-in tokens per success 26% lower at 5 questions per history.

## 11. Limits

Single run per repetition set (2 reps); one model; one workload type (one-message sessions); category attribution relies on the tap's per-request markers (verified to sum to the row totals); the "fixed prefix" is estimated from early main-agent calls of the same run; the earlier experiment's prompt size is inferred from its per-call cached/input counts, not from a saved prompt. The 22.7% figure exists only as a 10-question, non-significant subset; the 23% figure is the corresponding 48-question total.
