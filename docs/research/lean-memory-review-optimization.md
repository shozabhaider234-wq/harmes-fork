# Lean memory review optimization

Follows `docs/research/memory-ingestion-token-diagnosis.md` (`f3949804b4`). Goal: remove unnecessary evaluator context from the background memory review while keeping the memory-writing quality and the task accuracy gained by the retrieval fixes. The full 468-objective benchmark stays paused. Nothing is pushed or merged.

## 1. Result in one table

| | Original Hermes (A) | Current corrected, full-prefix review (B) | **Lean review (C)** |
|---|---:|---:|---:|
| **Y1–Y4, 2 reps**: correct | 15/40 | 26/40 | **29/40** |
| ingestion tokens | 4.09 M | 7.23 M | **5.70 M (−21% vs B)** |
| of which memory review | – | 2.13 M | **0.35 M (−83%)** |
| evaluation tokens | 4.94 M | 4.31 M | 4.38 M |
| total tokens | 9.03 M | 11.53 M | **10.07 M (−13% vs B)** |
| **tokens per success** | 602 k | 444 k | **347 k** (−22% vs B, −42% vs A) |
| **Z1–Z4 fresh, 1 rep**: correct | 8/20 | 12/20 | **14/20** |
| ingestion tokens | 2.38 M | 3.45 M | **2.47 M** (+4% vs A) |
| total tokens | 4.76 M | 6.09 M | **4.92 M** (+3% vs A) |
| tokens per success | 595 k | 507 k | **352 k** |
| **Multi-turn dev set (14 conversations/arm)**: review tokens | – | 807 k | **62 k (−92%)** |

Memory quality is unchanged within the noise of these sample sizes (section 5) and task accuracy is not lower (C ≥ B on both held-out sets; paired differences are not significant: Y C-vs-B only C 5 / only B 2, p = 0.45). Recommended: `memory.review_request: lean` with every other setting unchanged (section 9). The full-prefix review remains the default and the rollback.

## 2. Why the reviewer received the whole agent prompt

`agent/background_review.py::_run_review_fork` calls `build_cache_parity_fork`, which builds a second `AIAgent` that is **byte-identical to the live one** (system prompt, `tools[]`, reasoning config, provider pins) and runs `run_conversation(user_message=<review prompt>, conversation_history=<whole session snapshot>)`. It was designed so the review shares the parent's prompt-cache prefix (the original skill/memory reviews need the agent's tools and the whole conversation). The LLM-reconcile review (`memory.review_reconcile: llm`) reuses that fork although it needs none of it: its reply is a JSON list of operations, no tool may run (`reconcile` sets the whitelist to empty), and the prompt already lists the new user messages and candidate memories.

| Request | Full-prefix (current) | Lean (new) |
|---|---|---|
| system prompt + tool schemas | the agent's own system prompt and all 23–24 tool schemas, together ≈ 17.7 k tokens (not measured separately) | a 2-sentence system message (≈ 50 tokens), no tools |
| conversation | replayed: 5–34 messages | the new user messages only, each in full (≤ 8,000 chars), with the assistant reply it answered (≤ 500 chars) and the last 2 already-reviewed user messages (≤ 300 chars) |
| candidate memories | ≤ 60 records / 4,000 chars | same function, same limits |
| reply format and rules | `review_reconcile._PROMPT` | the identical text (`_TAIL`) |
| metadata | – | UTC time, session id |
| request size (Y ingestion, median) | **78.9 k chars, 21.7 k tokens** | **11.3 k chars, 3.1 k tokens** |
| request size (multi-turn dev, median) | 82.9 k chars, 18.9 k tokens, 34 messages | 5.4 k chars, 1.2 k tokens, 1 message |
| cached share | 84–87% | 0% (prefix below the provider's cache threshold) |

The full-prefix request does reuse the cache well (84–87% of its input), but its *uncached* residual (78.9 k tokens in the dev set, 329 k in Y) is larger than the whole lean request (51.9 k and 254 k), so lean is cheaper on every token category, not only in total (section 4).

## 3. Implementation

* `agent/review_lean.py` (new): `run()` makes one `call_llm(task="background_review", main_runtime=agent._current_main_runtime(), reasoning_config=<parent>)` with `[system, user]` messages and records usage to the parent session like a fork does.
* `agent/review_reconcile.py`: `prompt_lean()` builds the user message; the reply format/rules are shared with `prompt()` (`_TAIL`), so both modes ask for the same operations. Parsing, validation, provenance, approval staging, single-call reconciliation, the atomic store writes and the durable queue are untouched.
* `agent/background_review.py`: when `review_request: lean` and a reconcile batch exists, `_run_lean_review` replaces `_run_review_fork`; everything after (apply, mark processed, retries on malformed/stale replies, usage accounting) is the same code path.
* Config: `memory.review_request: "full" | "lean"` (default `full`, `hermes_cli/config_defaults.py`, `agent/agent_init.py`).
* Tests (`tests/agent/test_review_lean.py`, 5): the whole new message and the reply it answered are present, earlier reviewed context included, candidates included, same marker/format/rules as the full prompt, request far smaller than the agent prefix, usage recorded, the fork is never built, the flag. With the related existing suites (background review ×10 files, reconcile, learning, native review): **231 passed, 4 skipped**.

## 4. Token accounting and cache utilization

Multi-turn development set (`lean_dev.py`: conversations D, E, F, H, U, V, W of the earlier memory-writing experiments, 2 repetitions, 14 per arm, learning off, real Hermes, `gpt-6-luna` via `openai-codex`, throwaway profiles; arms differ only in `memory.review_request`):

| Review requests | Full-prefix | Lean |
|---|---:|---:|
| calls (jobs) | 43 | 44 |
| input tokens | 797,078 | 51,941 |
| cached input | 718,208 (90%) | 0 |
| uncached input | 78,870 | 51,941 |
| output | 10,276 | 10,429 |
| **total** | **807,354** | **62,370 (−92%)** |
| latency per review, mean / median | 8.1 s / 7.5 s | 11.4 s / 9.2 s |

Held-out ingestion (review calls only): Y1–Y4 full 2.13 M (95 calls; uncached 329 k, cached 1.71 M, output 95 k) → lean 0.35 M (93 calls; uncached 254 k, cached 0, output 98 k). On the assumed cost weights of the earlier reports (uncached + cached/10 + 6×output) that is 1.07 M → 0.84 M units (−22%): lean is cheaper under total-token accounting (−83%) and also under cache-discounted accounting. Real Codex prices were not available.

Caveat: **lean reviews are not faster.** Per-review latency is the same or higher (median 9.2 s vs 7.5 s in the dev set; exit-drain seconds per job 14.6 vs 9.1 in Y and 13.5 vs 8.9 in Z) because the lean request has no cache hit and the model reasons slightly longer (278 vs 148 reasoning tokens per review). For `hermes chat -q` the review runs in the exit drain, so one-shot sessions wait a few seconds longer; interactive sessions run it in the background.

## 5. Memory-quality comparison (development set, scored by the earlier experiments' scorer)

| 14 conversations per arm | Full-prefix | Lean |
|---|---:|---:|
| expected memories recalled (stored with the right content) | 132/136 | **135/136** |
| corrections applied to stored/earlier facts | 18/20 | 18/20 |
| outdated records left | 2 | 2 |
| redundant / near-copy records | 2 | 4 |
| polluted (should-not-store) records | 5 | 3 |
| right store (user vs memory) | 104/121 | 109/123 |
| right kind (semantic/episodic) | 125/132 | 132/135 |
| fresh-session answers right (subsequent task accuracy) | 87/88 | **88/88** |
| reviews without a committed operation | 10 of 43 (9 "only skip": the fact was already stored, 1 other) | 7 of 44 (6 only skip, 1 other); **no review in either arm returned an empty list** |

Per-conversation rows are in `rca/lean_summary.txt`. The two corrections each arm missed come from conversations U/V where the *main model's own* writes (`explicit_replace` vs `explicit_remember`) decide whether the stale record is replaced; the review skips because "a stored memory already says this". That behaviour is the same in both arms and varies run to run (full-prefix V r2 0/2, lean U r1 and V r1 1/2). Redundant records are slightly higher with lean (4 vs 2); the counts are too small to call it a difference but it is the item to watch.

Held-out store coverage (gold tokens present in the memd store): Y B 34/106 → C 32/106; Z B 16/51 → C 14/51 (original Hermes: 1/106 and 4/51, it keeps no structured store). Gold evidence reaching the model: Y 0.76 → 0.78, Z 0.87 → 0.73. Incorrect abstentions: Y 2 → 2, Z 3 → 1. Knowledge-update questions: Y 6/8 → 8/8, Z 3/4 → 3/4.

## 6. The 30 "no-op" reviews: not simply unnecessary

Mapping each Y review to its ingestion session (`rca/noop_reviews.py`; 31 reviews with ≤ 60 output tokens, 654 k input tokens):

| Class | Reviews | Input tokens |
|---|---:|---:|
| session carries no evidence for any question (unnecessary or irrelevant chatter) | 9 | 0.18 M |
| evidence present and fully stored by the end (correct abstention or duplicate) | 11 | 0.21 M |
| evidence present but **not (fully) stored** (information the review missed) | 11 | 0.26 M |

By form: 18 of 26 short "chat" statements (69%) were no-ops against 13 of 73 notes dumps (18%). So only **about 29% of the no-op reviews (≈ 6% of all reviews, ≈ 0.18 M tokens) are clearly unnecessary**, and more than a third are *misses* — arguing for a better reviewer, not for skipping. In the multi-turn dev set every no-commit review was an "only skip" (duplicate detection), none an empty list.

**Pre-gate verdict:** the existing selective detector already skips sessions without user statements (12 of 104 sessions queued nothing). A further cheap gate could at best remove ≈ 6% of reviews (≈ 0.18 M of 7.2 M ingestion tokens, 2.5%), and the gate cannot tell chat statements that matter from ones that don't without reading them; a false skip loses a fact permanently (11 of the 31 no-op reviews left evidence unstored). Not implemented. If pursued, the only defensible gate is semantic and conservative (skip when every segment of every new message has a near-identical stored record above a high similarity threshold), to be benchmarked for false skips against the 31 labelled reviews above before use. The lean reviewer already makes each of these 31 reviews ≈ 85% cheaper.

## 7. Cross-session batching (design only, not implemented)

Why five-turn batching does not engage: `nudge_interval: 5` counts turns inside one process; the benchmark (and `hermes chat -q` use) starts a new process per message, so every process ends with a session-end flush (0.91 reviews per message, section 3 of the diagnosis).

Proposed profile-level mechanism, after the lean reviewer has been evaluated independently (done here):

1. **Durable pending references.** At session end enqueue not a review but a `pending` row in the profile's review queue (`session_id`, message-id range, `created_at`, `has_correction_hint`); the queue and its crash recovery already exist (`review_queue.sqlite3`, `claimed_by_shutdown`).
2. **Flush rules.** Run one review over all pending ranges (oldest first, each range's messages in full, `earlier` context per session) when any holds: ≥ N pending user messages (default 5, the same number the in-process interval uses), oldest pending item older than T minutes (default 30), the next session starts with a memory-dependent message (the search note already detects these), profile shutdown after an idle period, or the pending text exceeds a token cap (lean prompt ≈ 8 k tokens).
3. **Immediate handling of explicit corrections/important statements.** A message that (a) the main model already wrote to memory itself, or (b) the existing selective detector flags as a correction of a stored fact (stored candidate with high similarity and a changed value), flushes at once; never wait on those.
4. **Evidence preservation.** The pending range references `state.db` messages, which are retained; the job stores the message keys (`user_messages` sha1 keys) so compaction or rewind cannot orphan them. A session whose messages are about to be pruned is flushed first.
5. **Availability in a new session.** Pending messages remain searchable through `history` (FTS5, the retrieval-fixes work) and the prefetch/snapshot "updates since" path; a session that begins while items are pending triggers the flush for its first memory-dependent message so recent facts reach the store before they are needed.
6. **Crash recovery and isolation.** Pending rows are keyed by `hermes_home_key`/profile id like the existing jobs; a crashed flush leaves rows `pending`; claims are leased. Reviews never read another profile's rows.
7. **Expected saving and risk.** For one-message sessions N = 3 would remove two thirds of review calls, but with the lean reviewer a review costs ≈ 3 k tokens, so the remaining saving is ≈ 0.2 M tokens per 8 histories (3.5% of the lean ingestion), against a measurable recall delay (earlier experiments: recall −3/26 at bg5/bg8, weaker event and placement quality). Verdict: **low value once the reviewer is lean**; revisit only if review count dominates again.

## 8. Procedural-learning overhead (kept separate)

The 69 learning evaluations of Y (167,692 tokens, 2.3 k per call, one per learning job) produced 1 procedure, never injected. Evidence from the preserved H3 learning database (17 sessions, `rca` analysis below): 18 jobs → 10 skipped free (`no_signal`), 8 evaluated, 7 of them returned "no reusable procedure" (standing preference, one-time update, memory cleanup) and 1 produced a procedure; the 4 evaluated sessions with no tool failure (`tool_calls: 1`, no follow-up) were all empty, the 4 with a tool failure included the one that produced the procedure.

Change (separate from the review, option `single_turn_signal_gate`, default on): a session-end/periodic review of **one user turn that merely used a tool** is evaluated only when the recorded signals show a tool or verification failure, a failed previous turn, a user follow-up, or a multi-step workflow (≥ 3 tool calls; option `workflow_tool_calls`); event triggers, sessions with two or more user turns, corrections and verifier results are unaffected, and experiences with no recorded signals keep the old rule. Replaying the H3 signals keeps all 4 failure-bearing evaluations (including the one that produced the procedure) and skips the 4 clean empty ones (`memd/tests/test_learning_gate.py`, 7 tests). Expected saving on Y-like ingestion ≈ 50% of 0.17 M = ~0.08 M tokens. The gate was active in the lean Y run (fx4) and in both Z runs; learning calls there were 42 (109 k tokens) against 69 (168 k) in the earlier Y run without it, but no live A/B of the gate alone was run, so the effect is **validated offline only** (the Z full-prefix and lean arms both had it: 20 vs 17 calls). Procedural learning is not disabled globally. Rollback: `single_turn_signal_gate: false`.

## 9. Recommended configuration and rollback

```yaml
memory:
  provider: hermes-memd
  save_mode: background
  selective_review: true
  nudge_interval: 5
  review_reconcile: llm
  review_stop: single
  review_request: lean        # new; "full" (default) restores the cache-parity fork
```
Everything else (embeddings, hybrid ranking, stable profile identity, FTS5 history, procedural retrieval, search note) is unchanged. Rollback is the single setting `review_request: full`; the full-prefix code path was not modified. Use `full` when a provider's prompt caching makes the fork cheap *and* tokens are not the metric (the earlier §34 experiment's smaller prompt), or when review latency matters more than tokens.

## 10. Limitations

* One model (`gpt-6-luna`), single run per cell on the fresh Z set (1 rep), 2 reps on Y and on the development conversations; sample sizes are small, differences in accuracy (+3/40, +2/20) are within noise (paired p = 0.45 and 0.63). The claim is *no loss of accuracy and a large token reduction*, not an accuracy gain. Y1–Y4 had been looked at for the previous diagnosis (not tuned on); Z1–Z4 are untouched.
* Main-agent tokens vary a lot between identical runs (the model sometimes writes memory itself, 3–10 `explicit_remember` calls per conversation); total-token comparisons on the dev set (8.50 M → 7.60 M) are therefore reported but not attributed to the review; the review-token comparison is the clean one.
* After the lean review, ingestion is still +39% over original Hermes on Y (5.70 M vs 4.09 M) and +4% on Z; the remainder is mostly main-agent rounds (+1.1 M on Y: the model's `memd_memory` lookups) and learning (0.1 M).
* Lean reviews are slower per review (cache-less, longer reasoning); with durable scheduling this is invisible interactively and adds a few seconds at the exit of one-shot sessions.
* Store coverage is unchanged at about one third of the gold tokens; improving what the reviewer stores (11 of 31 no-op reviews missed evidence) is the larger accuracy lever and a better use of effort than skipping reviews.
* The learning gate is validated offline only, and it was active in the Z full-prefix arm and in both lean arms but not in the earlier Y full-prefix run, so the Y C-vs-B ingestion difference includes ≈ 0.06 M of gate effect; the review saving (1.78 M) is unaffected.
* Redundant records were 4 vs 2 in the dev set; monitor.

## 11. Files

Code: `agent/review_lean.py`, `agent/review_reconcile.py` (`prompt_lean`), `agent/background_review.py`, `agent/agent_init.py`, `hermes_cli/config_defaults.py`, `memd/clients/python/learning_runner.py`; tests `tests/agent/test_review_lean.py`, `memd/tests/test_learning_gate.py`. Harness: `benchmarks/memory_architecture/lean_dev.py`, `lean_worker.py`, `rca/lean_summary.py` (+`.txt`), `rca/lean_live_summary.py` (+`.txt`), `rca/noop_reviews.py`, world sets `HELDOUT3` (Z1–Z4, `validation/validation-heldout3.json`), `MA_REVIEW_REQUEST=lean` selects arm C in `runner.py`. Results: `results/lean-dev`, `results/fx4-lean-y`, `results/fx5-z-ab`, `results/fx5-z-lean`.
