# Memory retrieval fixes and validation

Follows `docs/research/memory-retrieval-root-cause-analysis.md` (commit `01aaa726bf`). New architecture checkpoint:
git tag `memory-retrieval-fixes-checkpoint-1` (`72b7f0523b`) on branch `memd/memory-retrieval-fixes`; the pre-fix line
(`memd/single-memd-tool` @ `01aaa726bf`) and the original benchmark rows are untouched. The full 468-objective benchmark remains paused.

## 1. Confirmed root causes (recap)

| # | Cause | Fix |
|---|---|---|
| D1 | memd namespace was `sha256(absolute profile path)`; a copy at another path saw none of its records | persistent profile identity (`memd/identity.json`), legacy namespaces adopted without rewriting |
| D2 | `memd_memory(history)` was a literal full-query substring match | restored ranked FTS5 search through `SessionDB.search_messages`, paged |
| D3 | recall capped at `top_k=10` per namespace even for `detail="exhaustive"`, with no way to say "more exist" | recall reports truncation; new `list` action enumerates all matching records with pagination and counts |
| D4 | history snippets could not be read in full | `source(limit, cursor)` reads a whole message in slices |
| D5 | tool and snapshot text implied the startup list covered earlier conversations | guidance rewritten (section 6) |
| D6–D8 | harness: "and" lists, gold tracking, profile-file reads, suspension timeouts, clone integrity | harness fixes (section 8) |

### Why the earlier FTS5 history work was not in the benchmarked code (call chain and git history)

`memd_memory` tool schema → `MemdMemoryProvider.handle_tool_call` actions table → `search_sessions` → a raw `SELECT … WHERE instr(lower(content), lower(?))>0` on a
read-only connection to `state.db` → JSON list. `SessionDB` was never on that path.

The ranked FTS5 implementation exists: commits `1be47eb562` ("search session history by keywords, not the whole phrase") and `59fb2e18d9` ("leave this chat's live turns
out of history search inside the query"), authored 2026-12-02 on the side branch `memd/fix-history-search`, based on `7a4e5909b4` (2026-12-01). `git merge-base --is-ancestor`
shows neither commit is an ancestor of `memd/single-memd-tool`, the line on which the complete-architecture and memory benchmarks were built. They were **never merged into
the benchmarked line**: not a regression (nothing was removed), not a bypass, not a duplicate; an unintegrated side-branch fix. Both commits were cherry-picked unchanged
(authorship preserved; `cc5c80b360`, `965915348e` here) and then extended.

## 2. Exact code changes

| File | Change |
|---|---|
| `memd/clients/python/profile_ids.py` (new) | persistent identity: `ensure`, `read`, `peek`, `aliases`, `adopt`, `forget`, legacy-namespace adoption, shared-daemon fork |
| `memd/clients/python/hermes_bridge.py` | `profile_identity` uses it (cached by file mtime, falls back to the path-derived id if the file cannot be written); pipe name stays path-derived; source refs accept legacy aliases; `search_sessions` (cherry-picked) uses `SessionDB.search_messages` with the live session excluded in SQL; new `history_page`, `list_records`, `_recall`/`_recall_result` (truncation metadata, `limit`), `resolve_source(limit, cursor)`; tool schemas and sole-tool description |
| `memd/clients/python/memory_paging.py` (new) | cursors (query-bound, tamper-checked), `list_page` (whole-token matching, stable `(created_at, id)` order, token budget, `total`, `has_more`, `truncated`, `store_changed`, `term_hits` on empty results) |
| `memd/clients/python/initial_context.py` | "Never listed here" lines say earlier chats are not in the list; memd-only header tells the model what to call next |
| `memd/clients/python/profile_reclaim.py` | peers compared with `peek` (never writes into another profile) |
| `hermes_state_search.py` | `session_id` filter and `exclude_live_session_id` applied in SQL on every search route (cherry-picked) |
| `benchmarks/memory_architecture/*` | harness fixes, held-out histories, scorer v2 (section 8) |

## 3. Namespace and identity design

* **Where:** `<profile>/memd/identity.json` = `{profile_id, created_at, last_home, origin: new|adopted|fork, aliases[], parent_id?, migration?}`. Namespace is `hermes:<profile_id>` (+`:user`) exactly as before; only where the id comes from changed.
* **New profile:** random UUID. Two independent profiles never share an id (test `test_independent_profiles_sharing_one_daemon_never_see_each_other`, `test_concurrent_profiles_keep_their_own_records`).
* **Move / restore / transfer / restart:** the file travels with the directory; `last_home` is updated (`test_moved_and_restored_profiles_keep_their_id`; real daemon: `test_a_moved_restored_or_transferred_profile_still_finds_its_memories`).
* **Clone (intentional inheritance):** the copy keeps the id and so sees the inherited records; its store file, daemon pipe (still path-derived) and subsequent writes are its own, so the base is untouched (`test_a_clone_inherits_memories_and_writes_stay_in_its_own_store`; the harness additionally fingerprints the base before every question).
* **Shared daemon + copy:** if the copy uses an explicit non-default (shared) endpoint while the original still exists, it would write into the original's namespace; it is forked to a new id (`origin: fork`, `parent_id`) and starts without the inherited records (`adopt` inherits explicitly). A moved profile on a shared daemon (original gone) keeps its id.
* **Existing databases (migration):** a profile without `identity.json` pins the namespace its own store already holds as its id: this path's hash if present, else the single foreign legacy namespace, else (ambiguous) a new id with a warning. **No record is rewritten, moved or deleted**; the previous path hash stays an alias, so old `hermes://<hash>/…` source refs still resolve. Reversible: `profile_ids.forget(home)` (delete the file) restores path-derived behaviour while the profile sits where it was created. Verified on real data: the preserved rep-1 H3 base profile (namespace written under its old path) copied to a new path recalls its gold memories (`results/…`, section 7).
* **Failed migration:** a damaged `identity.json` raises `IdentityError` and is never replaced (minting a new id would orphan every record); a failed write (read-only / full disk) falls back to the namespace the store holds for this process, leaves no partial or `.tmp` file, and retries next start (`test_a_failed_identity_write_falls_back…`); concurrent first use produces one id (`test_concurrent_first_use_yields_one_id`).

## 4. Restored historical search

`history` now returns `{results, returned, offset, has_more, next_cursor, sessions}`; results are ranked FTS5 matches (keywords in any order, exact identifiers, OR-relaxed when no message has every word) over user and assistant messages, snippets of the matching region, `source_ref` per hit. Compacted messages stay searchable (`active=1 OR compacted=1`), rewound/undone and hidden helper-session messages do not; the live session's turns are excluded in SQL so the question never crowds out real matches; a subagent searches only its parent's session (`test_subagent_history_stays_in_its_parent_session…`). `source(source_ref, limit, cursor)` reads the full message in slices.

Versus native `session_search` on the preserved H3 history, replaying the model-generated history queries of **both** arms (`rca/history_compare_v2.py`): gold tokens reached (best query per question, 15 gold tokens over 6 questions)

| System | Gold tokens reached |
|---|---:|
| native Hermes `session_search` (limit 10) | 13/15 |
| old memd history (literal substring) | 2/15 |
| **new memd history, page 1 (5 results)** | **15/15** |

Not weaker than the native tool on this evidence; it returns snippets (≤ ~400 chars) where `session_search(detail=full)` returns windows, which is why `source` slicing exists.

## 5. Exhaustive vs targeted retrieval

* **Targeted** is unchanged: `recall` is hybrid top-k (`top_k` 10 per namespace) under the 300/1000/2000/4000-token budgets. It now adds `returned`, `omitted`, `truncated`, `may_have_more` and a pointer to `list`/`history` only when something was cut or more candidates may exist, so ordinary results stay as small as before.
* **Exhaustive:** `list` enumerates every stored record containing the query terms (whole-token match; `match=all|any`, `kind`, `include_superseded`), stable order, `total`, per-page `returned`, `has_more`, `next_cursor`, `truncated` (token budget ended the page), `count_only`. It is a deterministic structured scan, so counts are exact for stored records and it does not claim anything about unextracted history (`scope` field says so; an empty result shows `term_hits` and states it does not show the facts were never said). Cursors are bound to the query, reject replay against another query, and flag `store_changed`.
* Nothing is injected automatically: every page is fetched by an explicit call, and each page obeys the token budget.
* Tests (`memd/tests/test_memory_paging.py`, 12): 12 / 130 / 250 matches walked page by page with no duplicates and stable order; partial pages never claim completeness; exact counting with distractors; token-budget pages continue exactly where the budget stopped; cursor misuse; superseded/expired handling; empty-result explanation; history paging across 7 sessions; 400-slice reading of a long message.

## 6. Snapshot and tool guidance

The compact snapshot was *complete for eligible standing facts* but the sole-tool text said it "holds every saved durable fact: answer from it without calling anything", which the model read as covering earlier conversations. Changes (token-neutral for tasks that need no memory):

* sole-tool description: the list holds standing facts, **not** what was said in earlier conversations; answer from it only when it plainly contains the fact; otherwise recall → history (question keywords, page with cursor) → `source` slices for cut-off snippets; `list` for counts/totals/"all"; say unknown only after those are empty; **do not call memory for self-contained questions** (arithmetic, general knowledge, current system state).
* snapshot "Never listed here" line: "past transcripts (what was said in earlier chats)"; memd-only header names the next calls. The "Complete: all N facts" status line is unchanged (a test pins that it must stay shorter than the partial status).

## 7. Tests

Unit and integration tests added or changed (all green unless noted in section 11):

| File | Tests |
|---|---|
| `memd/tests/test_profile_identity.py` | 13: new/independent/relocation/backup-restore/adoption/ambiguity/clone/shared-daemon fork/damaged file/concurrency/peek/failed write |
| `memd/tests/test_profile_identity_daemon.py` | 6 with a real memd daemon: relocation + restore + transfer, legacy-copy (the benchmark defect), clone isolation, shared-daemon isolation, shared-daemon fork, 4 concurrent profiles |
| `memd/tests/test_memory_paging.py` | 12 (section 5) |
| `memd/tests/test_history_search.py`, `tests/hermes_state/test_search_session_filter.py` | cherry-picked: keywords, live/undone/compacted/tool/hidden exclusion, subagent scope, SQL-level filters |
| `tests/agent/test_memory_benchmark_harness.py` | 11: scorer v2, profile-file detection, gold-tracking boundaries, suspension overlap, clone identity/integrity fail-closed, held-out coverage |
| adjusted | `test_hermes_bridge.py`, `test_provider_setup.py` (new history result shape), `test_compact_initial_context.py` (unchanged status text) |

**Final run** (`memd/tests`, `tests/agent/test_compact_initial_context.py`, `tests/agent/test_memory_benchmark_harness.py`, `tests/hermes_state/test_search_session_filter.py`): **265 passed, 7 skipped, 2 failed**. Both failures are pre-existing and unrelated: `test_write_checks.py::test_repeat_correction_conflict_and_event_are_told_apart` fails identically on the pre-fix baseline `01aaa726bf` (checked with the memd binary supplied); `test_compact_initial_context.py::test_memd_memory_replace_and_remove…[direct]` passes alone and in its own file but fails when run after `memd/tests`, on the baseline too (order-dependent test pollution). Scheduled for a separate fix; not touched here.

## 8. Benchmark validity fixes (harness only, independent of the architecture)

* **Clone identity & isolation:** before every question the runner fingerprints the base profile and checks that the clone carries the base's memory identity (`check_clone`, fail closed); the base is never run in.
* **Suspension:** a heartbeat thread records gaps > 60 s; a timeout overlapping a gap is an infrastructure failure and is retried, not scored.
* **Set scorer v2:** `A, B, and C` / `A and B` parse like `A, B, C` (`SCORER_VERSION = 2`; no rep-1 row was affected; names containing "and" are not split).
* **Profile-file access:** tool calls touching the question's profile (home, `base/`, `state.db`, `memd/`, `learning/`, `memories/`) now set `private_path_access` and score the row as failed ("invalid"). The old detector only looked for benchmark-package markers, so it missed three rep-1 cases (A H4-A4 read request dumps; B H3-B2 searched its `learning/` directory — which is also why that row showed gold "reaching" the model).
* **Gold tracking:** matching is on unescaped text (not `json.dumps`) and short/identifier-like gold values must stand alone (`7` no longer matches `2026-07-17`).
* **Background completion:** unchanged mechanism (drain pass + exit-time drain); verified by the ingest rows.
* **Preserved results:** `results/rep1-static/validity.json` lists the 48 B static eval rows (D1), the 2 suspension timeouts and the 2 profile-file cases as invalid; the rows themselves are not edited. Corrected runs use new stage ids (`fix-diag-*`, `fx-heldout`) and the checkpoint tag.

## 9. Targeted diagnostic evaluation (H3 development set, 8 questions)

Not a benchmark: one history, one run per cell, used to develop the fixes. Every question ran on a **clone at a new path** of the preserved post-ingestion profile (the situation that used to hide all memories); only the plugin code differs. `A` and the invalid `B as run` are the original rep-1 rows.

| Configuration | A1 | A3 | A4 | B1 | B2 | B3 | B4 | B5 | correct | wrong-abstain | gold reached (mean) | memory calls | tokens (k) | uncached input (k) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A original Hermes (rep 1) | ✓ | ✗ | ✓ | ✓ | ✗ | ✓ | ✓ | ✓ | 6/8 | 2 | 0.88 | 0 | 1079 | 305 |
| B as run in rep 1 (cloned path, invalid) | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✓ | 1/8 | 6 | 0.21 | 13 | 709 | 244 |
| B path fixed only (old plugin, same path) | ✗ | ✗ | ✗ | ✓ | ✗ | ✗ | ✗ | ✓ | 2/8 | 2 | 0.62 | 8 | 514 | – |
| C identity + FTS5 history | ✗ | ✗ | ✓ | ✓ | ✗ | ✓ | ✓ | ✓ | 5/8 | 1 | 0.75 | 12 | 663 | 165 |
| D C + paging, list, guidance | ✓ | ✗ | ✓ | ✓ | ✓ | ✗ | ✓ | ✓ | 6/8 | 2 | 1.00 | 17 | 797 | 179 |
| D2 D + per-term list hits | ✓ | ✗ | ✓ | ✓ | ✗ | ✗ | ✓ | ✓ | 5/8 | 2 | 0.88 | 15 | 738 | 213 |
| D3 D2 + read whole message (source slices) | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 7/8 | 1 | 1.00 | 21 | 863 | 195 |
| D4 D3 + earlier-conversation search note (checkpoint 2) | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 7/8 | 1 | 1.00 | 21 | 987 | 284 |


* Contribution of each change (single runs, so differences of 1 question are within noise): fixing only the benchmark/profile path **1/8 → 2/8**; stable identity + restored FTS5 history **→ 5/8**; paging/`list`/guidance **→ 6/8**, then per-term hits and message slices **→ 7/8**; the later search note kept 7/8 (D4).
* Gold evidence reaching the model rose from 0.21 (as run) / 0.62 (path fixed) to 1.00 (mean fraction of gold tokens seen by the main model).
* Incorrect abstention on answerable questions: 6 → 2 → 1. Memory-tool calls: 13 (all empty) → 21 (productive). Total tokens 709k → 987k (original Hermes: 1,079k); uncached input 284k for D4 vs 305k for A.
* Still failing: **A3** (exhaustive count over many long dump messages). The model finds the dumps through `history`, reads one with `source`, and answers UNKNOWN instead of aggregating across all of them; original Hermes fails the same question. **B3** failed once (D) only because the sandboxed unattended mode blocked `terminal`/`execute_code` for a date subtraction and the model abstained instead of computing 109 by hand: evidence was complete (`gold 1.0`), so this is a model/tooling behaviour, not memory, and it affects both arms.
* Retrieval latency (offline, real daemon, INT8 embeddings, `rca/latency.py`; median of 7 calls): recall 29 ms (85 ms with `limit=100`), history page 19 ms, `list` 30 ms, `list count_only` 30 ms. First call after daemon start ≈ 2.5 s (model load).
* History search quality on the model's own queries (`history_compare_v2.py`): gold tokens reached 15/15 (new) vs 13/15 (native `session_search`) vs 2/15 (old).
* Offline evidence from the root-cause report still stands: ranking (hybrid/keyword/vector, INT8) was never the problem, so thresholds, embedding precision and hybrid ranking were left unchanged.


> **Correction (added with the ingestion diagnosis).** The first version of this report summed both the per-session ingestion rows and the cumulative `ingest-final` row, so every ingestion figure was doubled (8.05 M / 14.32 M instead of 4.09 M / 7.23 M) and "total tokens" and "tokens per success" were overstated for both arms. The relative ingestion overhead is essentially unchanged (+77% instead of +78%); the all-in tokens per success advantage is **−26%**, not −17%. `rca/heldout_summary.py` is fixed. Details: `docs/research/memory-ingestion-token-diagnosis.md`.

## 10. Fresh held-out validation (real Hermes, `gpt-6-luna` via `openai-codex`, same ingestion histories for both arms)

Design: new histories never used for development (`world.HELDOUT_SPECS` X1–X4, `HELDOUT2_SPECS` Y1–Y4; new seeds, entities and noise; 2 small ≈8k-token and 2 medium ≈24k-token histories each), 5 questions per history = 20 per set: 4 retrieval (B1), 4 knowledge-update (B4), 4 multi-session (B2), 4 exhaustive aggregation (A3), 4 abstention/conflict (2×B5, 2×A4). Semantically similar distractors come from the generator's disjoint noise pools. Arm A = pinned original Hermes (native memory, session search, compression unchanged); arm B = the complete optimized architecture at the checkpoint named below. Ingestion, background reviews and procedural learning are counted in the totals. Scorers frozen (v2), gold answers inaccessible to agents; profile-file reads score as failures. Stage ids and checkpoint tags below are new; the original rep-1 rows are untouched.

### 10.1 Checkpoint 1 on X1–X4 (rep 1 only) — used to find the remaining defect

```
stages ['fx-heldout']: 40 evaluated questions, 8 ingestion rows

ARM A: success 11/20  eval tokens 2,908,911  ingestion+background 1,965,479  total 4,874,390  tokens/success 443,126  eval tokens/success 264,446  uncached eval input 673,345
   retrieval (exact/paraphrased)      3/4
   knowledge update                   3/4
   multi-session reasoning            1/4
   exhaustive aggregation             1/4
   abstention / conflict              3/4
   gold reached model: mean 0.67, complete in 10/19; incorrect abstentions 6; memory calls 0, history calls 66

ARM B: success 10/20  eval tokens 2,008,137  ingestion+background 3,265,556  total 5,273,693  tokens/success 527,369  eval tokens/success 200,813  uncached eval input 491,593
   retrieval (exact/paraphrased)      4/4
   knowledge update                   2/4
   multi-session reasoning            1/4
   exhaustive aggregation             0/4
   abstention / conflict              3/4
   gold reached model: mean 0.71, complete in 9/19; incorrect abstentions 4; memory calls 47, history calls 0

paired (20 pairs): only A 3, only B 2, both 8, neither 7; exact McNemar p=1.000
```

With checkpoint 1 (`memory-retrieval-fixes-checkpoint-1`) the architecture reached parity with original Hermes (10/20 vs 11/20) but four of its ten failures made **no memory call at all** (answered or abstained from the startup list), which is the snapshot-completeness illusion of section 6. Because X1–X4 had then been looked at, they were retired as a validation set; a partially started second repetition (`fx-heldout-r2`, aborted when the code changed) is kept for the record only.

### 10.2 Checkpoint 2 on the fresh set Y1–Y4 (2 repetitions, `memory-retrieval-fixes-checkpoint-2`)

Checkpoint 2 = checkpoint 1 + the search note for messages that depend on earlier conversations (`task_prefetch.earlier_conversation_note`; ~40 tokens, only on such messages; unrelated prompts are unchanged).

```
stages ['fx2-heldout']: 80 evaluated questions, 16 ingestion rows

ARM A: success 15/40  eval tokens 4,941,215  ingestion+background 4,091,258  total 9,032,473  tokens/success 602,164  eval tokens/success 329,414  uncached eval input 1,051,507
   retrieval (exact/paraphrased)      6/8
   knowledge update                   6/8
   multi-session reasoning            0/8
   exhaustive aggregation             0/8
   abstention / conflict              3/8
   gold reached model: mean 0.54, complete in 15/38; incorrect abstentions 17; memory calls 0, history calls 101

ARM B: success 26/40  eval tokens 4,305,186  ingestion+background 7,228,138  total 11,533,324  tokens/success 443,589  eval tokens/success 165,584  uncached eval input 970,256
   retrieval (exact/paraphrased)      8/8
   knowledge update                   6/8
   multi-session reasoning            4/8
   exhaustive aggregation             0/8
   abstention / conflict              8/8
   gold reached model: mean 0.76, complete in 21/38; incorrect abstentions 2; memory calls 105, history calls 0

paired (40 pairs): only A 0, only B 11, both 15, neither 14; exact McNemar p=0.001
```

| | Original Hermes (A) | Optimized + fixes (B) |
|---|---:|---:|
| Success (2 reps × 20) | 15/40 (37.5%) | **26/40 (65.0%)** |
| Rep 1 / rep 2 | 7/20, 8/20 | 14/20, 12/20 |
| Paired outcomes | only A 0 · only B 11 · both 15 · neither 14 (exact McNemar p = 0.001) | |
| Retrieval 4+4 / Knowledge update 4+4 | 6/8, 6/8 | 8/8, 6/8 |
| Multi-session 4+4 / Exhaustive aggregation 4+4 | 0/8, 0/8 | 4/8, 0/8 |
| Abstention & conflict 4+4 | 3/8 | 8/8 |
| Incorrect abstentions | 17 | 2 |
| Evaluation tokens (all 40 questions) | 4.94 M | 4.31 M (−13%) |
| Ingestion + background + learning tokens | 4.09 M | 7.23 M (+77%) |
| **Total tokens** | 9.03 M | 11.53 M (+28%) |
| **Tokens per successful task (all costs)** | 602,164 | **443,589 (−26%)** |
| Evaluation tokens per success | 329,414 | 165,584 (−50%) |
| Uncached evaluation input | 1.05 M | 0.97 M |

Cluster caveat: the 40 questions come from 4 histories × 2 repetitions; pairs are matched per question and repetition, but histories are a source of correlation, so p = 0.001 is indicative rather than a precise confidence level. Both repetitions point the same way (+7 and +4 questions).

Honest reading: (i) the fixes turn a broken memory pipeline (rep-1 static suites: 5/48 = 10%) into one that beats original Hermes on fresh conversational-memory tasks at lower total cost per success; (ii) B's advantage is largest on abstention/conflict and multi-session questions and on evaluation cost; (iii) **ingestion/background memory writing costs 77% more tokens than original Hermes** (see `memory-ingestion-token-diagnosis.md`), and with few questions per history that cost only amortizes because B also succeeds more often; (iv) neither arm solves exhaustive aggregation (0/8 each).


## 11. Remaining failures and known limitations

1. **Exhaustive aggregation is unsolved by both arms** (A3 0/8 for each on fresh tasks; 0/1 on H3). `list` gives exact counts over stored records and `history` pages transcripts, but the model stops after reading one or two long dump messages instead of walking every page and recomputing. A deterministic aggregation helper over parsed transcript lines is the next candidate; it was not built because no held-out evidence yet shows what shape the data takes in real use.
2. **Ingestion/background cost**: +77% tokens vs original Hermes on identical histories (7.2 M vs 4.1 M over 8 ingestions). The per-success total still wins here only because of the higher success rate.
3. **Search note is a heuristic**: it fires on phrases such as "earlier conversations", "I told you", "what did we decide" (tested on 7 positive and 8 negative phrasings); a question that depends on history without such wording relies on the tool description. In checkpoint 2, 3 of 14 B failures still made no memory call (Y3-B4 once, Y4-A3 twice).
4. **Template reuse**: held-out histories use the same question templates and noise pools as the development histories (new seeds, entities and layouts). They test generalization to unseen data, not to unseen task types.
5. **Single model, single provider run** (`gpt-6-luna`); results vary run to run (H3 development: 5/8–7/8 for near-identical code).
6. **Unattended-mode tool blocking** (`-q` blocks `terminal -c` and `execute_code`) causes avoidable abstentions on arithmetic in both arms (H3-B3, H3-B2); not a memory issue, untouched.
7. **Identity**: a copy served by a shared daemon forks and loses inherited memory until `adopt` is run; clones on separate stores inherit everything. The legacy-namespace adoption is verified on real rep-1 data but pins the old hash as the permanent id (cosmetic, not functional).
8. **Not run**: INT8-vs-FP32 and threshold ablations (ranking was exonerated), the gold-evidence upper bound, no-prefetch/no-snapshot ablations, the 1/5/10 concurrent-agent RAM test after the change (the daemon and embedding path are unchanged), and the rest of the 468-objective benchmark.
9. Two flagged rows in the fresh runs (A: Y1-B5 r2 read profile files; A: Y2-A3 r2) are scored as failures by the new detector; excluding them changes neither conclusion.
10. Pre-existing flaky/failing tests listed in section 7 remain.

**Recommendation:** the memory pipeline now works on fresh tasks; it is reasonable to resume the full benchmark with the corrected harness, with three caveats stated up front in its report: the static-suite Arm B results of rep 1 are invalid and must be re-run, aggregation tasks are expected to stay near zero for both arms, and ingestion cost must be reported as a first-class number.

## 12. Rollback

* Code: `git checkout memd/single-memd-tool` (@ `01aaa726bf`) restores the pre-fix architecture; the fixes are four commits on `memd/memory-retrieval-fixes` (`git revert` each, or reset the branch).
* Identity: a profile that already has `memd/identity.json` keeps working under the old code **only while it sits at its original path** (the old code derives the id from the path); to roll a single profile back run `profile_ids.forget(home)` (deletes the file) before the move. Records are never rewritten by the migration, so no data rollback is needed; legacy aliases stay inside the file for source-ref resolution.
* Tool surface: removing the `list` action and the `cursor`/`limit` parameters only changes the schema text; old callers that send neither keep working (`history` returns a dict now; old callers parsing a list must be updated, as the two adjusted tests were).
