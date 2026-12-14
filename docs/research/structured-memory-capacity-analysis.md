# Structured memory capacity and retention

Frozen architecture: `a59ebfd243` (lean review, `background_save_guard: capacity`, `search_note_asks_only`). Question: is the drop in structured-memory coverage (32/106 → 22/106 gold tokens) an unnecessary capacity restriction or a weakness of the background reviewer? Conclusion first: **neither justifies changing the frozen architecture.** The capacity limit is real, inherited and saturates in every history, but what it loses is overwhelmingly incidental notes-dump data; raising it did not improve task results; the one clear defect found (the review selector never sees third-person updates) is fixed behind a flag that is **left off**, because it showed no benefit on fresh data. Nothing is pushed or merged; the full benchmark remains paused.

## 1. The 2,200-character limit — what it is

| Question | Answer (source) |
|---|---|
| Where defined | `hermes_cli/config_defaults.py:1324-1325`: `memory_char_limit: 2200`, `user_char_limit: 1375`, with the comment "~800 / ~500 tokens at 2.75 chars/token". Read by `tools/memory_tool.py:77-78` and `agent/agent_init.py:1445-1446`; the memd provider builds its native store with the same keys (`memd/clients/python/hermes_bridge.py` `create_native_store(memory_char_limit=…)`). |
| Inherited from original Hermes? | Yes: it is upstream Hermes's bound on the `MEMORY.md`/`USER.md` text injected into the system prompt (`tools/memory_tool_store.py:100-104`, `_char_limit` at 230-231, add/replace refusals at ~287-300 and ~363). |
| Which categories | Only **semantic ("standing") records**, per target: `memory` 2,200 and `user` 1,375 characters. Episodic records have their own limit, `EPISODIC_CHAR_LIMIT = 100_000` (`memd/clients/python/native_store.py:17`, `_char_limit` 57-61). |
| Rust storage or interface only | Interface only. The Rust daemon enforces whatever budget the *client* sends on a native-compatible edit (`memd/crates/memcore/src/native.rs`: `NativeEdit.limit` / `other_limit`, check at 341-345 uses `chars().count()`); the SQLite/vector store itself has no cap, and `store`/`retrieve`/`inventory` are unlimited. |
| Unit | Characters (Unicode scalar count of the joined entries), not bytes or tokens. |
| Background writes | Subject to the same budget: `reconcile_apply` sends `limit = MemoryStore._char_limit(...)` for semantic ops and `episodic_char_limit` for the other kind (`native_store.py:339-360`). A write that does not fit returns status `full`; `review_reconcile.apply` then calls `_defer` (`agent/review_reconcile.py:355-361, 404`), which **parks it as a pending approval proposal** ("memory full: …"). Parked proposals are not records: not searchable, not in the snapshot. |
| When the limit is reached | Main-agent `remember`/`replace` get the upstream "Consolidate now … all in this turn" error (the loop already limited by `background_save_guard: capacity`); reviewer writes are parked as above. |

### Why it exists in this architecture, and is storage independent of the prompt?

Mostly historical compatibility, but it currently also protects one real invariant. The startup list has its own token budget (`DEFAULT_TOKEN_BUDGET = 1500`, `agent/compact_initial_context.py:13`; `_build_lines` in `memd/clients/python/initial_context.py` clips to the budget and says "Partial: n of m"), so *prompt size* is independent of storage size. **But completeness is not independent:** the single-`memd_memory`-tool surface is only granted for a *complete* list (`MEMD_ONLY_MARKER`, `initial_context.py:213-216`, `compact_initial_context.py:_single_tool_request`). The two caps sum to 3,575 characters ≈ 1,300 tokens, always under 1,500, so the list is always complete. Measured on the four W histories: if the parked facts were standing facts the list would need **1.1 k–6.8 k tokens** (frozen: 1.7 k, 2.7 k, 3.4 k, 6.8 k), i.e. partial in 3–4 of 4 histories, and the model would get the native `memory` tool back. In the V run below, capacity ×2 already produced partial / non-single-tool snapshots in 2 of 4 histories and ×10 in 3.

## 2. What is in the store (W1–W4, both configurations re-ingested with review logging)

Re-ingested W1–W4 with the lean-only and frozen configurations, logging every review (`CX_REVIEW_LOG` hook in the benchmark tap; `rca/ingest_trace.py`, `rca/capacity_analysis.py`):

| per history | lean-only | frozen |
|---|---|---|
| standing semantic chars | 2,074–2,103 / 2,200 (saturated in 4 of 4) | 2,061–2,142 |
| standing records | 26–37 | 16–35 |
| episodic records / chars | 50–132 / 3–8 KB of 100 KB | 32–176 / 2–11 KB |
| **parked proposals** ("memory full") | 18, 40, 84, **230** | 45, 80, 112, **285** |
| reviews containing a `full` write | 20 of 47 | 21 of 47 |
| DB size | ≈ 5.9 MB each (almost all fixed) | ≈ 5.8–6.1 MB |

So storage is nowhere near limited (episodic uses 3–10% of its budget, the DB is flat); the *standing* tier is full after the first few notes dumps and everything the reviewer files as `semantic` afterwards is parked. The standing tier is filled mostly with incidental dump facts ("The ops notes give conflicting ownership for atlas-store…", "…list two data volumes attached to mesh-ctl…"): in the W3 example 6 of 16 records are such, and 15 of 16 came from the reviewer.

### Gold facts held by lean-only but not by the frozen configuration (52 gold tokens)

lean-only 16/52 stored, frozen 10/52; held by both 8, held by frozen only 2, lost by both 34. The eight lean-only-only tokens (`rca/capacity_analysis.txt`):

| Token (question kind) | Why frozen lacks it |
|---|---|
| `media-store`, `6370`, `metrics` (aggregate, multi-fact sum: dump data) | reviewer wrote them; store full → parked |
| `2,000` (a budget payment statement) | reviewer wrote it; store full → parked |
| `gw-east30…`, `45 days` (updates) | reviewer saw the evidence and wrote nothing for it |
| `4868`, `14 days` (updates: "now listens on port 4868", "From now on EU customers get 14 days") | **no review ever received the message** (section 3) — in lean-only the main agent's own write had saved them |

Frozen tokens lost, by cause (52 total): 28 reviewer saw the message and wrote nothing for that fact; 8 written but parked as full; 6 never reached a review; 10 stored. By question kind the lost tokens are dominated by **aggregate and multi-fact questions over notes dumps (A3: 21 of 25 tokens lost, 17 omitted and 4 parked; B2: 7 of 12 lost)**, i.e. incidental historical details that the transcripts hold and that `history` search retrieves. Durable categories: updates (B4) lost 8 of 8 tokens in frozen (4 never reviewed, 3 omitted in long messages, 1 full); preferences (B1) 4 lost (2 never reviewed, 2 omitted).

**Does a stored fact matter for the answer?** Over 153 evaluated lean-family questions (Y, Z, W): all gold stored 17/18 correct (94%), none stored 81/103 (79%), some stored 22/50 (44%); the "some" class is mostly aggregate questions that are hard either way, and updates with none stored still scored 17/20 because `history` finds them. Coverage measured as exact gold substrings also undercounts paraphrased facts (B1 preferences scored 36/36 with "no gold token stored").

## 3. Reviewer completeness

Findings from the review logs (`rca/reviewer_completeness.txt`, `rca/unreviewed_sessions.txt`):

1. **Extraction instructions are not the main problem.** For short user statements the reviewer lost only 2 gold tokens in each arm, both because the store was full (`full`), never because it declined to record them. The reviewer prompt is also shared by every other path.
2. **Dumps:** the 25–28 "saw it, wrote nothing for that fact" tokens are in long pasted notes (>1,500 characters; a dump carries ~30 facts). The reviewer files conflicts and a subset; 5–15 per arm have no operation citing that fact. These are the incidental details the transcript store exists for; "remember everything" would turn the standing tier into a copy of the dump. Replies for large dumps exceed 8,000 characters (5–7 per arm), which my log truncated, so six "unparsable" entries are an analysis artifact (the real replies parsed: 42/42 and 40/40 untruncated ones parsed, no retries).
3. **Capacity:** 20–21 of 47 reviews had at least one write refused as `full`; reviewer writes never fail otherwise.
4. **Defect — the selective pre-gate never reviews third-person updates (verified).** `agent/review_selector.py::is_statement` requires an "I/we/our/us/me" cue (`_ABOUT_USER`). In each configuration 6 of 52 ingestion sessions never reached any review: "Maya Idris has taken over report-exporter…", "Small change for ledger-worker: … now listens on port 4868", "From now on, EU customers get 14 days…", "Update: the report-exporter request timeout is 898 ms now…". These are exactly the update statements. In lean-only the main model's own `remember` happened to save some; the frozen `capacity` guard ends that rescue when the store is full, which explains why updates lost most. A second latent defect: `unsaved_statements` treats *any* `memory`/`memd_memory` call in a turn as having saved (even `recall`), so a statement answered after a lookup is skipped (not hit in these sessions because they use the session-end path, which does not apply that filter).
5. Not issues: candidate presentation (the same 60-record/4,000-char candidate set is used by both reviewers), earlier context (new messages are carried in full), output limit (`MAX_REPLY_TOKENS` 4,096 not reached), reconciliation (no `stale`, no retries).

## 4. Controlled experiments (fresh histories V1–V4, 1 repetition, real Hermes, `gpt-6-luna`)

Offline analysis confirmed that capacity loses *some* valuable updates (4 of 52 gold tokens in short statements) but mostly incidental data, and that a larger cap changes snapshot completeness, so a small live check was run on never-used histories (`world.HELDOUT5`), all arms identical except the one setting (initial context budget 1,500, prefetch/retrieval budgets, embeddings, ranking, lean reviewer, learning, FTS5 history, capacity-loop guard unchanged):

| | frozen (2,200 / 1,375) | + `review_statements: broad` | capacity ×2 (4,400 / 2,750) | capacity ×10 (22,000 / 13,750) |
|---|---:|---:|---:|---:|
| correct | 11/20 | 12/20 | 13/20 | 12/20 |
| updates (B4) | 2/4 | 3/4 | 4/4 | 2/4 |
| incorrect abstentions | 2 | 2 | 1 | 1 |
| gold reached the model | 0.76 | 0.85 | 0.90 | 0.76 |
| store coverage (gold tokens) | 11/53 | 7/53 | 10/53 | 15/53 |
| ingestion tokens | 2.58 M | 2.85 M | 2.41 M | 2.37 M |
| main-agent ingestion rounds | 117 | 132 | 110 | 109 |
| memory-review tokens (calls) | 231 k (49) | 186 k (52) | 197 k (50) | 195 k (46) |
| evaluation tokens | 2.41 M | 2.55 M | 2.31 M | 2.21 M |
| **total tokens** | 4.99 M | 5.41 M | 4.72 M | 4.58 M |
| tokens per success | 454 k | 451 k | 363 k | 382 k |
| history/memory calls in evaluation | 65 | 65 | 61 | 57 |
| snapshots that kept the single tool / lost it | 4 / 0 | 4 / 0 | 4 / 2 | 4 / 3 |
| memd DB bytes (4 profiles) | 249 M | 243 M | 238 M | 240 M |
| agent / daemon RAM peak (median MB) | 356 / 71 | 356 / 72 | 356 / 72 | 353 / 73 |

Paired against frozen: broad 2 vs 1, ×2 2 vs 0, ×10 3 vs 2 (only-arm vs only-frozen) — none distinguishable from run-to-run noise at n = 20, one repetition. Reading:
* **Capacity** (×2, ×10): store coverage rose only from 11 to 10–15 of 53 gold tokens, accuracy and tokens moved within noise (−6 to −8% total tokens, partly because partial snapshots reintroduce the native tool surface and change main-agent behaviour); DB size and RAM unchanged. More stored records did not translate into measurably better tasks, and ×2 already costs the single-tool surface in half the histories.
* **`review_statements: broad`**: +1 correct and +9 points of gold reaching the model, but +8% total tokens (+14% main-agent rounds, more reviews) and *lower* store coverage; no demonstrated benefit.

## 5. Decision and recommendation

* **Retain the frozen architecture unchanged.** The cap is inherited and coupled to snapshot completeness, the facts it excludes are mostly incidental dump data that transcripts and `history` cover, and larger capacities showed no task benefit while changing the tool surface.
* `memory.review_statements: broad` (built here: `agent/review_selector.py`, `agent/review_context.py`, `agent/turn_finalizer.py`, 12 unit tests in `tests/agent/test_review_selector_broad.py`) fixes the verified selector gap (+10% reviews on the generated histories: 27 of 310 sessions newly accepted, 6 questions still rejected). It is **off by default and not in the optimized config**, since its benefit is not shown; enable it when third-person update statements matter more than ~8% extra tokens.
* **Known limitations to carry into the comprehensive benchmark and report:** (1) standing memory saturates at ≈ 2.1 k characters, overflow reviewer writes are parked (18–285 per history) rather than searchable; (2) third-person updates never reach the reviewer with the default selector; (3) coverage measured by gold substrings is a diagnostic, not a quality target; (4) memory-dependent answers rely on `history` for what the structured tier lacks.
* **If this is revisited later, the smallest sound correction** is to store reviewer overflow as retrievable but not-listed records (a `semantic` record excluded from the startup list by a tag) instead of parking it, so capacity and snapshot completeness stop being coupled; it needs a snapshot-eligibility filter and a native-view filter and was not built because no benefit was demonstrated.

## 6. Token implications and caveats

Frozen architecture token profile is unchanged by this investigation. The flags measured here add +8% (selector) or change the tool surface (capacity), neither recommended. One repetition of 20 questions per arm; ±2 questions is noise; coverage numbers are exact-substring diagnostics. The earlier "11 no-op reviews that left evidence unstored" could not be re-examined directly (profiles were deleted); the W re-ingestion replaces it. Pre-existing failing tests: `memd/tests/test_native_review.py::test_store_larger_than_one_message_loads_and_edits` fails on the baseline too.

Files: `rca/capacity_analysis.py` (+`.txt`, `.json`), `rca/reviewer_completeness.py`, `rca/unreviewed_sessions.py`, `rca/selector_offline.py`, `rca/capacity_summary.py` (+`.txt`); results `results/cap-lean`, `cap-frozen` (stores, reviews, traces), `fx7-v-*`.
