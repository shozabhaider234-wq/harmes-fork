# Main-agent memory overhead

Follows `docs/research/lean-memory-review-optimization.md` (`040d6b0325`). Three questions: (1) consolidate the lean reviewer, (2) find out why the main agent still makes extra memory calls during ingestion and what they cost, (3) validate the learning gate on its own. The full benchmark stays paused and resumable. Nothing is pushed or merged.

## 1. Result

| | Lean reviewer only (previous checkpoint) | **+ `background_save_guard: capacity` + `search_note_asks_only` (frozen)** |
|---|---:|---:|
| Fresh W1–W4, 2 reps: correct | 29/40 | **30/40** |
| ingestion tokens | 5.88 M | **4.77 M (−19%)** |
| main-agent ingestion tokens (rounds) | 5.35 M (276) | **4.26 M (223)** |
| evaluation tokens | 4.52 M | 4.41 M |
| total tokens | 10.41 M | **9.18 M (−12%)** |
| tokens per success | 359 k | **306 k (−15%)** |
| `memd_memory` calls during ingestion | 111 | 51 |
| incorrect abstentions | 2 | 2 |
| knowledge updates / multi-session | 7/8, 5/8 | 8/8, 5/8 |
| gold reaching the model | 0.83 | 0.86 |
| **store coverage** (gold tokens in memd) | 32/106 | **22/106** ← lower |

Paired against the lean-only run: only-frozen-correct 4, only-lean-only-correct 3 (not significant). Accuracy did not drop and tokens per success fell by 15%, but **store coverage fell by about a third**, which is the caution to carry forward (section 6). The stricter variant (`background_save_guard: true`, skip every unrequested model write) saved less per success (−6.5%), scored 27/40 and abstained incorrectly 4 times; it is available but not recommended.

Combined with earlier results (Y1–Y4, Z1–Z4, W1–W4): original Hermes 23/60 on Y+Z, full-prefix 38/60, lean 43/60; the frozen architecture adds another ~15% fewer tokens per success on W relative to lean-only (W was not run for original Hermes in this round).

## 2. Consolidation of the lean reviewer

* `memd/optimized/config.yaml` now sets `review_request: lean` (rollback comment: `full`); the global Hermes default stays `full` (`hermes_cli/config_defaults.py`), so only profiles that merge the optimized configuration change.
* The benchmark profile builder (`complete_architecture/common.py::CONFIG_B`) uses the same keys; `MA_REVIEW_REQUEST=full` builds the rollback arm.
* Verified in real Hermes processes: in the Y1–Y3 ingestion trace run (profiles built from the optimized config) every review request is the lean prompt; the W runs show review tokens of ≈ 2.7–3 k per review, against ≈ 21 k for the full-prefix fork (`rca/main_overhead.py`, usage logs in `results/ingest-trace*`). `memd/tests/test_optimized_config.py` additionally asserts the shipped config activates the lean path and that `full` switches it off.
* Reconciliation, retrieval, provenance, approval and durable scheduling are untouched (231 related tests passed on the previous checkpoint; 69 targeted tests pass now).

## 3. Why the main agent makes extra memory calls — verified

Method (`rca/ingest_trace.py`, `rca/main_overhead.py`): re-ingested Y1–Y3 (34 sessions) with the optimized lean arm, exporting every session's tool calls with arguments and results next to the HTTP usage tap. Each `memd_memory` call is classified and **priced by the follow-up round it causes**: after an assistant message with tool calls the agent sends one more request (system prompt + 23 tool schemas + the whole history) to read the results; that request's tokens are split over the calls of the round. All 26 calls came in rounds of their own (none were issued in parallel), so every call is a complete extra main-model round that replays the ~18 k-token prefix: mean 18.3 k tokens per call, **89% of it cached** (so about 2 k uncached tokens per round: cheap in cache-discounted accounting, large in raw tokens).

Baseline lean arm, 34 sessions, 84 main requests, 1.58 M main-agent tokens, **26 memory calls = 476 k tokens (30% of main-agent tokens)**:

| Category (rules in `main_overhead.py`; chains of one search counted together) | Calls | Round tokens | % of main |
|---|---:|---:|---:|
| capacity consolidate-and-retry loop after a model-initiated save | 7 | 135 k | 8.5% |
| redundant lookup for a plain statement (search chains with no question) | 7 | 131 k | 8.3% |
| model-initiated save the user did not ask for (background mode: the review saves) | 4 | 70 k | 4.4% |
| necessary conflict resolution (compare a notes dump with stored records) | 3 | 49 k | 3.1% |
| necessary retrieval of previously stored information ("same rule as before", etc.) | 2 | 37 k | 2.3% |
| explicit user-requested memory operation ("please remember…", "keep that in mind") | 2 | 34 k | 2.2% |
| repeated retrieval of the same evidence | 1 | 20 k | 1.2% |

So **about 22% of main-agent tokens (≈ 355 k) were avoidable work and about 8% were legitimate** (conflict resolution, necessary retrieval, explicit requests). By cause:

1. **Capacity loops (8.5%).** Two statement sessions (a retention policy change and a budget charge) triggered a `remember` that failed because the native store was at 2,190–2,200 of 2,200 characters; the tool's error says "Consolidate now… all in this turn", and the model then made 3–4 more `replace`/`remove` attempts (each a full round) until one fit. The review would have saved the same fact after the session.
2. **Searching for plain statements (8.3%).** "Finance also signed off $500 … on top of the other Q3 lines we've discussed. That's all for now." produced recall, history and two `source` reads (4 rounds, 72 k) because my earlier search note fires on "we've discussed", although the message asks nothing; a similar chain happened for "ledger-api now listens on port 4827".
3. **Unrequested model saves (4.4%)** despite `save_mode: background` ("From now on…", "owner now", "for now it's Oscar"). The tool text asks the model not to save unless requested; it does so in about 1 of 6 statement sessions.
4. One repeated identical history search.

Not assumed unnecessary: the 7 "necessary" calls (conflict checks for notes dumps and "same rule as before" requests) are exactly the historical searches that fixed incorrect abstention; they were left alone, and the explicit requests are written as before.

## 4. Safe optimizations implemented (independent flags, off by default)

| Flag | Where | What it does |
|---|---|---|
| `memory.background_save_guard: capacity` | `memd/clients/python/hermes_bridge.py::handle_tool_call`, `agent/memory_context_budget.py`, `agent/agent_init.py` | Only with `save_mode: background`. A `remember/replace/remove` the user did not ask for (`task_prefetch.explicit_memory_request`: remember/forget/keep in mind/note that/make a note/…) is still attempted; if the store is full the consolidate-and-retry message is replaced by "Memory is full… the background review consolidates… do not retry" (the full-store error is raised by `remember` and returned by `replace`; both are caught). Explicit requests and writes that fit are untouched. |
| `memory.background_save_guard: true` | same | Unrequested writes are not performed at all; answered with a note (not recommended, see section 1). |
| memd.json `search_note_asks_only: true` | `task_prefetch.earlier_conversation_note(asks_only=True)` | The "search before saying unknown" note is added only to messages that ask or request something (question mark, request verbs such as give/tell/list/check/compare, "same rule"); a plain statement no longer gets it. Questions and the held-out prompts are unchanged. |

Tests: `memd/tests/test_background_save_guard.py` (9), `test_task_prefetch.py` (+explicit/asks cases), `test_optimized_config.py` (+2); guidance for historical questions, the search note on questions, and explicit memory requests are covered by the existing and new cases.

Not implemented (evidence says low value or risk): duplicate-lookup blocking (1 repeated call in 26; a blocked identical search still costs the round), combining compatible memory requests (no parallel calls were issued; the calls in the chains depend on earlier results), further weakening of the search guidance, cross-session batching and review skipping (design kept in the lean report).

## 5. Effect on the dev trace (same Y1–Y3 histories, one run each)

| | Lean baseline | `background_save_guard: true` + asks-only note |
|---|---:|---:|
| main requests | 84 | 72 |
| `memd_memory` calls | 26 | 12 |
| main-agent tokens | 1.584 M | 1.386 M (−12.5%) |
| capacity loops | 7 calls | 0 |

(This was a development run; the stricter flag shown here is the one later rejected on accuracy/coverage.)

## 6. Validation on fresh histories W1–W4 (not used for development)

Three configurations, real Hermes, `gpt-6-luna` via `openai-codex`, same ingestion histories, 2 repetitions each, learning on (default gate): lean only; lean + `background_save_guard: true`; lean + `capacity` (frozen). Numbers in section 1 and `rca/guard_summary_*.txt`.

| 2 reps, 40 questions | lean only | guard `true` | guard `capacity` (frozen) |
|---|---:|---:|---:|
| correct | 29 | 27 | 30 |
| ingestion tokens | 5.88 M | 4.91 M | 4.77 M |
| main-agent rounds | 276 | 231 | 223 |
| memory-review tokens | 384 k | 407 k | 384 k |
| learning + outcome tokens | 108 k | 62 k | 76 k |
| total tokens | 10.41 M | 9.06 M | 9.18 M |
| tokens per success | 359 k | 335 k | **306 k** |
| incorrect abstentions | 2 | 4 | 2 |
| store coverage | 32/106 | 28/106 | 22/106 |

Findings and caveats:
* The two guards remove 40–55% of ingestion memory calls (111 → 65 / 51); the token saving is real but moderate because most main-agent cost is the ordinary rounds of each session (about 2.1 rounds per session even without any memory call).
* Accuracy is not lower for `capacity` (30 vs 29). Differences of ±2 on 40 questions are within run-to-run noise (this benchmark family varies by ±10% between identical runs).
* **Store coverage fell** under both guards (32 → 22/106 for `capacity`). The model's own writes were a second source of stored facts, and the reviewer alone stores fewer of the gold tokens (the lean report found 11 of 31 no-op reviews had missed evidence). Retrieval still reached the same or more evidence (gold reached the model 0.83 → 0.86) because transcript search covers what the store lacks, but a lower store means a lower ceiling for questions answered from structured memory and for the startup snapshot. This is a real cost of the flag and the first thing to improve in the reviewer.
* `search_note_asks_only` was not separated from `capacity` in the W runs (both on in the frozen arm); the development trace attributes ≈ 8% of main tokens to statement lookups, so most of the saving beyond capacity loops likely comes from it.
* Rejected: `background_save_guard: true` (accuracy −2, incorrect abstentions 4, coverage −4/106, smaller token benefit).

## 7. Learning gate validated independently

Setup: the trajectory-learning live suite (`benchmarks/trajectory_learning/live/suite2.py`: training tasks with scripted corrections and abstain controls, then held-out and control tasks), 2 independent replicates, arm C = gate on (default), arm G = gate off (`single_turn_signal_gate: false`), nothing else different (`run_suite2.py --arms CG`).

| per replicate pair | C (gate on) | G (gate off) |
|---|---|---|
| learning jobs: evaluated / skipped free | 10 / 3 and 11 / 3 | 12 / 0 and 12 / 0 |
| learning tokens | 32.8 k and 35.6 k | 33.5 k and 39.1 k |
| procedures learned (active) | 5 (3) and 3 (2) | 1 (1) and 4 (3) |
| held-out tasks passed | 2/6 and 4/6 | 2/6 and 3/6 |
| control tasks passed | 5/6 and 5/6 | 6/6 and 5/6 |
| procedure injected into test sessions | 7 and 5 of 12 | 0 and 5 of 12 |

* The gate skipped 3 sessions per replicate; they were the two "temporary instruction" abstain controls and one tail range of an already-evaluated session. Learning tokens differ by ≈ 6% in total; the differences in procedures learned (8 vs 5) and in held-out passes are within the large run-to-run variation of this suite (one replicate pair each way).
* **Replay on the gate-off arm** (`rca/gate_replay.py`): of 26 evaluated jobs the gate would have skipped 6, all of which returned "no reusable procedure"; it would have kept **all 7 jobs that produced a procedure** and 13 empty ones. The H3 replay in the lean report agrees (4 failure-bearing sessions kept including the one that produced the procedure; 4 clean empty ones skipped).
* Limit: this suite contains no case of a *clean successful single-turn* discovery without any failure or follow-up, so the gate's one possible blind spot (a ≤ 2-tool-call success that teaches something) is untested by data; such a session is still evaluated when it ends with ≥ 3 tool calls (`workflow_tool_calls`), has a follow-up turn, a failure or a verification failure. Rollback: `single_turn_signal_gate: false` under `learning.prime.trajectory`.

## 8. Frozen architecture for the comprehensive benchmark

`memd/optimized/config.yaml` + `memd.json`:
`save_mode: background`, `selective_review: true`, `nudge_interval: 5`, `review_reconcile: llm`, **`review_request: lean`**, **`background_save_guard: capacity`**, compact snapshot with the single `memd_memory` tool, `task_prefetch`, **`search_note_asks_only`**, learning gate on (default), embeddings/hybrid ranking/profile identity/FTS5 history/paging unchanged. Benchmark builder defaults match (`MA_REVIEW_REQUEST=full`, `MA_MAIN_GUARD=0|1` select rollback/alternative arms; the run `meta` records both). Git: this checkpoint's commit on branch `memd/memory-retrieval-fixes`.

## 9. Remaining limitations

* One model; W is 2 repetitions of 20 questions per arm; accuracy differences of 1–2 are noise. The claim is "no accuracy loss and −12% total / −15% per-success tokens against lean-only", not an accuracy gain.
* Store coverage fell (32 → 22/106); the structured memory is now almost entirely what the reviewer writes. Improving reviewer coverage (see the lean report: 11 of 31 no-op reviews missed evidence; the 2,200-character native capacity is also hit in medium histories) is the main open item and may be a better lever than any further call-count reduction.
* The classification of calls is rule-based (counts are small: 26 calls in 34 sessions); the examples behind each category were read by hand and are in the traces (`results/ingest-trace*`).
* Absolute ingestion cost is still above original Hermes (W was not run for original Hermes here; on Y and Z the lean arm's ingestion was +39% and +4% over original); total tokens per success are lower mainly because of the higher success rate.
* The capacity flag changes only what the model is told after a failed unrequested write; if the reviewer cannot consolidate (cap hit again) the fact can be lost until a later review.
* Files: `rca/ingest_trace.py`, `main_overhead.py`, `guard_summary.py`, `gate_suite_summary.py`, `gate_replay.py` and their `.txt` outputs; world set `HELDOUT4` (W1–W4); results `results/ingest-trace`, `ingest-trace-guard`, `fx6-w-lean`, `fx6-w-guard`, `fx6-w-cap`.
