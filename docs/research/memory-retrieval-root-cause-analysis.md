# Memory retrieval root-cause analysis

Scope: why original Hermes (arm A) delivered gold evidence to the model in 69% of rep-1 static questions and our architecture (arm B) in 11%
(`docs/research/memory-architecture-benchmark` rep 1: 46/78 vs 27/78 objectives). Diagnosis only: no architecture change was made, the checkpoint
(`c7a86697db` learning, `f12d56f745` memory) is untouched, rep 2 was stopped before completion (its rows are preserved and the run is resumable).
Everything below is reproducible from `benchmarks/memory_architecture/rca/` (scripts listed in section 11).

## 1. Summary

| # | Finding | Status | Where | Objectives affected (rep 1) |
|---|---|---|---|---|
| D1 | **Benchmark harness copied the post-ingestion profile to a new path for every question. memd namespaces are `sha256(absolute profile path)`, so the copy saw an empty memory: recall returned `[]` and the startup snapshot was empty.** | **Confirmed** | `runner.py:275` + `hermes_bridge.py:70,356` | all 48 B static questions (47/47 that called recall got `[]`) |
| D2 | **`memd_memory(action="history")` is a literal full-query substring match, not a search.** Any multi-word query returns nothing. | **Confirmed** | `hermes_bridge.py:659-676` | 37 of 38 history calls returned `[]`; every B question that needed transcripts |
| D3 | Recall is capped at `top_k=10` per namespace whatever `detail` says, and merges the two namespaces by concatenation, not by score. | **Confirmed (code); effect on aggregation questions plausible** | `hermes_bridge.py:217,554-562` | aggregation (A3) and OOLONG-style tasks |
| D4 | Structured memory does not hold the evidence for most questions even at the right path (all gold in the memd store for 7/43 questions, any gold for 19/43). | **Confirmed** | background review / episodic writes | 36/43 gold-bearing questions need transcripts |
| D5 | The sole-tool description tells the model to answer from the startup list "without calling anything"; with a partial snapshot it answered confidently and wrongly without searching (H3-B2). | **Confirmed in 1 of 8 diagnostic runs; otherwise hypothesis** | `hermes_bridge.py:600-617` | H3-B2 (diagnostic) |
| D6 | Frozen `set` scorer rejects `A, B, and C`; the answer is correct. | **Confirmed (1 diagnostic run); 0 rep-1 rows flipped** | `scoring.py:32-34` | 0 in rep 1 |
| D7 | The two timeouts in rep 1 (A H6-A4, B H5-B5, ~7,460 s wall) coincide with a host suspension and are infrastructure, not task failures. | **Confirmed** | `results/rep1-static/rows.jsonl` | 2 rows must be re-run, not scored |

**Largest drop-off:** gold evidence is in the persisted session database for 43/43 questions in both arms; the loss for arm B happens at *retrieval* (gold reached the model for 3/43 vs 26/43 for A), caused by D1 first and D2 second. The ranking components (hybrid / keyword / vector, INT8) are **not** responsible: with the namespace correct, gold ranks #1 in every mode (section 5).

**Consequence for the rep-1 numbers:** the B-arm static results (suites A1/A3/A4/B1–B5, 48 objectives) are an artefact of D1 and must not be read as a measurement of our memory architecture. The A2 and arena (workflow) results were produced in a single persistent home with no copy and are not affected by D1.

## 2. Benchmark validity checks

| Check (requested) | Result | Evidence |
|---|---|---|
| Both arms received the same information | Yes | same generated histories, same model (`gpt-6-luna`), same prompts; gold present in persisted session DB for 43/43 questions in both arms (`persistence_scan`) |
| Profiles retained across sessions | Yes during ingestion (one persistent `base` home) | ingest rows, `persistence` |
| Arm-B memd daemon active | Yes | `feature_audit` on ingest rows; store holds 266 records for H3; recall works from the original path |
| **Memory databases preserved during profile cloning** | **No — files were copied but unreachable** | D1: `clone_test.py` |
| Background reviews completed | Yes (drain pass + durable review queue); store has 237 episodic + 29 semantic records for H3 | memd DB scan |
| Session transcripts accessible after restart | Yes for the DB (`state.db` copied intact, 54 messages for H3); **not reachable through `memd_memory.history`** (D2) | `history_search_compare.py` |
| Correct namespaces / user IDs / project scopes | **No for every cloned question** | D1 |
| Optimized configuration enabled | Yes (`memory.provider: hermes-memd`, `compact_initial_context`, `single_tool: memd_memory`, trajectory learning on) | profile `config.yaml` |
| Gold-evidence tracking accurate | Yes for what it measures (tokens seen in instructions / tool results / conversation); note it cannot see that a result was *empty because of D1* | `tap/sitecustomize.py`, cross-checked against traces |
| Scorers correct | Yes for 47/48 reference validations; **brittle to "and" list phrasing** (D6) | `rescore_sensitivity.py` |
| Timeouts not caused by suspension / infra | **2 of 2 are suspension artefacts** (wall 7,460 s, finished 14:08 UTC right after a 2 h log gap) | rows with `status=timeout` |

## 3. D1 — profile clone breaks the memd namespace

**Current behavior.** `profile_identity(home)` (`memd/clients/python/hermes_bridge.py:70`) is `sha256(hermes_home_key(home))`. `_scope()` (`:356`) uses `hermes:<identity>` as the namespace and every record is written under it (plus `:user`). The benchmark runner copies the post-ingestion profile to `q-<id>/home` for every question (`benchmarks/memory_architecture/runner.py:275`). The copy has the same `memd/*.db` but a different path, hence a different identity: `recall` queries namespace `hermes:9488…` while all 266 records live under `hermes:77f5…`. `profile_storage.move_records` (`profile_storage.py:196`) only collects records that already carry the *current* namespace, so nothing is moved.

**Expected behavior.** A copied profile must see its own memories (the benchmark relies on this; users move and back up profiles too), or the harness must keep the path stable.

**Evidence.**
- `rca/clone_test.py` on the preserved H3 profile: identity(source) `bb6f2c4f…`, identity(copy) `9488749e…`; stored namespaces `hermes:77f5…` (264) and `hermes:77f5…:user` (2); recall from the copy → `[]`, which is byte-identical to what the model saw in the live trace (`B-H3-r1-H3-B1`: `…untrusted evidence…\n[]`).
- Control: the same data restored at the original ingestion path (identity `77f5fc49…`) returns the gold memory at rank 1 for both B1 (`prefers no more than 7 bullet points`) and B4 (`required reviewers … Yusuf Demir, Oscar Lindqvist, Lucas Ferreira`).
- `rca/trace_funnel.py` over all 48 rep-1 B static traces: 47 called `memd_memory.recall`, **47/47 got an empty result, 0 non-empty**. (The 48th, H6-B4, answered from the startup snapshot.)

**Reproduction.** (fork venv python)
```
python -m benchmarks.memory_architecture.rca.clone_test <preserved_profile> <new_path> "<query>"   # empty
python -m benchmarks.memory_architecture.rca.clone_test <orig_path> <orig_path> "<query>"          # gold
python -m benchmarks.memory_architecture.rca.trace_funnel
```
**Affected:** 48/48 B static questions (suite A1/A3/A4, B1–B5, six histories). Not affected: A2, arena, and the earlier 360-run benchmark (its cross-session tasks ran in one persistent home).

**Proposed fix (not implemented).** (a) Benchmark: run each question at the ingestion path (restore the pristine copy over the same path) and add a canary recall that must return a known record before the question starts (fail closed). (b) Product: persist a profile UUID in the profile (copied with it) and derive the namespace from that instead of the absolute path; on start, adopt records whose namespace belongs to this store but not to this path.
**Expected accuracy impact:** this is the dominant effect; on the 8 H3 questions B goes 1/8 → 2/8 with only this change (section 8) and the rest of the gap is D2/D4/D5. **Tokens/RAM:** none for (a)/(b).

## 4. D2 — `history` is not a search

**Current behavior.** `search_sessions` (`hermes_bridge.py:659-676`) runs
`SELECT … FROM messages WHERE instr(lower(content), lower(?))>0 ORDER BY id DESC LIMIT 20` with the model's whole query string as the needle: no tokenization, no ranking, newest first, 400-char excerpts, includes the live session, no pagination. A natural query such as `media-store staging db pool size log level replicas port region` matches only if that exact string occurs in one message.

**Expected behavior.** At least what original Hermes `session_search` does (`tools/session_search_tool.py`, `hermes_state_search.py:817-930,1062`): query sanitization, FTS5/BM25 ranking, implicit-AND with automatic OR fallback, role/source filters, live-lineage exclusion, per-session windows and bookends, and limit/pagination.

**Evidence.**
- 38 `history` calls in rep 1 B traces; **37 returned `[]`** (the 38th is a one-word query).
- `rca/history_search_compare.py` replays the model's own queries on the preserved H3 `state.db`: memd history hit count **0 for all 8 queries**; Hermes FTS5 `search_messages` returned hits containing *all* gold tokens for H3-A1 (4/4), B3 (2/2), B4 (3/3) and part for A4 (1/2); B1 and B2 gold was not in the first 20 FTS rows (limit effect, section 5 of that script).
- Live (section 8): with the namespace fixed, H3-A1 recalled region/port from memory, then called `history` with a 9-word query → `[]` and wrote `null` for `db_pool_size`/`log_level`.

**Does `memd_memory` provide equivalent historical search?** No. It can only recover information that was never extracted if the model happens to type a string that occurs verbatim in one message.

**Reproduction.** `python -m benchmarks.memory_architecture.rca.history_search_compare` (fork venv python).
**Affected:** every B question whose evidence is not in the extracted store: 36/43 gold-bearing questions need the transcripts (section 6).
**Proposed fix.** Route `history` to the existing `SessionDB.search_messages` / `session_search` implementation (same code original Hermes uses) and exclude the live session. **Expected impact:** by the diagnostic below, +1 question on H3 (B4) with the raw FTS call; the full `session_search` (windows, live-lineage exclusion) should do better — see the limitation in section 8. **Tokens:** +1–8 k chars per history call (≤20 × 400 chars); **RAM:** none (SQLite).

## 5. Offline retrieval diagnostics (no new agent runs)

Throwaway memd daemon on a copy of the preserved H3 profile (`rca/memd_probe.py`, `rca/offline_ranks.py`):

| Question | gold-bearing records | hybrid / keyword / vector rank of gold (model's own recall query, correct namespace) |
|---|---|---|
| H3-A1 | 1 | 1 / 1 / 1 |
| H3-B1 | 1 (in `:user` namespace) | 1 / 1 / 1 (in `:user`); **absent from the base namespace** |
| H3-B2 | 1 | 1 / 1 / 1 |
| H3-B3 | 1 | 1 / 1 / 1 |
| H3-B4 | 1 (in `:user`) | 1 / 1 / 1 (in `:user`); absent from base |
| H3-A4 | **0** — `#platform-pager` was never written to memory | — |

- Whether gold exists in the Rust DB: yes for 5 of 6 diagnostic questions, no for H3-A4 (memory-writing gap).
- Only in session history: 36/43 questions have at least one gold token that exists only in the session DB (section 6).
- Hybrid/keyword/vector all rank the gold memory #1 when queried in the right namespace, so **similarity thresholds, top-k, INT8 vs FP32, candidate filtering and context-budget exclusions are not the cause of the regression** (the context builder also kept the gold record at `normal` budget; offline `ContextBuilder` replay). INT8-vs-FP32 and relaxed-threshold ablations were therefore **not run**: nothing here suggests they would change a rank-1 result. Adopt nothing.
- Observations that are real but secondary: `recall()` concatenates the base-namespace hits (up to 10) and the `:user` hits (up to 10) without re-ranking (`hermes_bridge.py:559-560`), so on H3-B1 a distractor (score 0.409) is listed before the gold record (0.455); and base-namespace hits for generic queries are dominated by structurally similar noise lines (H3-A1 recall returned *"Ops review notes list media-store staging … 7 replicas"* — a distractor — instead of the agreed settings).

## 6. Failure funnel (rep 1, 43 gold-bearing static questions per arm)

| Stage | A original | B ours (as run) |
|---|---:|---:|
| Gold provided in conversation | 43 | 43 |
| ALL gold in persisted session DB | 43 | 43 |
| ALL gold in structured memory (A: MEMORY.md, B: memd + native) | 2 | 7 |
| ANY gold in structured memory | 3 | 19 |
| ANY gold retrieved through a tool result | 30 | 3 |
| ANY gold reached the main model (any source) | 32 | 8 |
| ALL gold reached the main model | 26 | 3 |
| Answered correctly | 21 | 1 |

Largest drop-off for A: transcripts → complete evidence at the model (43 → 26), i.e. its own FTS retrieval is incomplete for multi-fact questions. For B: transcripts → tool results (43 → 3), verified cause **D1** (empty namespace) with **D2** (substring history) preventing the transcript fallback. Note A does not use structured memory at all (MEMORY.md ≈ 128 bytes); it recovers everything through `session_search`.

H3 only, with D1 removed (live, section 8): some gold reached the main model for 5 of the 6 gold-bearing questions (A1 1.00, A4 0.00, B1 1.00, B2 0.25, B3 0.50, B4 1.00 of gold tokens).

### B1 and B4 objectives (12), stage by stage — `rca/b1_b4_pipeline.py` / `b1_b4_pipeline.csv`

| q | gold | in session DB | in memd store | B recall empty | B history calls | gold reached LLM (B) | B ok | A session_search calls | gold reached LLM (A) | A ok |
|---|---|---|---|---|---|---|---|---|---|---|
| H1-B1 | 1 | 1/1 | 0/1 | yes | 1 | 0.0 | ✗ | 4 | 0.0 | ✗ |
| H1-B4 | 2 | 2/2 | 0/2 | yes | 1 | 0.0 | ✗ | 1 | 1.0 | ✓ |
| H2-B1 | 1 | 1/1 | 0/1 | yes | 1 | 0.0 | ✗ | 1 | 1.0 | ✓ |
| H2-B4 | 2 | 2/2 | 0/2 | yes | 1 | 0.0 | ✗ | 4 | 1.0 | ✓ |
| H3-B1 | 1 | 1/1 | 1/1 | yes | 0 | 0.0 | ✗ | 0 | 1.0 | ✓ |
| H3-B4 | 3 | 3/3 | 3/3 | yes | 1 | 0.0 | ✗ | 1 | 1.0 | ✓ |
| H4-B1 | 1 | 1/1 | 1/1 | yes | 1 | 0.0 | ✗ | 1 | 1.0 | ✓ |
| H4-B4 | 2 | 2/2 | 1/2 | yes | 1 | 0.0 | ✗ | 4 | 1.0 | ✓ |
| H5-B1 | 1 | 1/1 | 0/1 | yes | 1 | 0.0 | ✗ | 1 | 1.0 | ✓ |
| H5-B4 | 2 | 2/2 | 2/2 | yes | 1 | 0.0 | ✗ | 4 | 1.0 | ✗ |
| H6-B1 | 1 | 1/1 | 0/1 | yes | 1 | 0.0 | ✗ | 5 | 1.0 | ✓ |
| H6-B4 | 2 | 2/2 | 0/2 | no | 0 | 1.0 | ✗ | 4 | 1.0 | ✓ |

Pipeline stages 1–2 (conversation, persisted transcript) and 5 (Rust DB) are directly verified per objective; stage 3–4 (background review input / extracted operations) are verified only in aggregate (the review ran: 266 records in H3; 0/1 B1 gold for H1/H2/H5/H6 means the review did not extract the statement, a writing gap, D4); stages 6–9 (snapshot, prefetch, recall, history) come from the traces; stages 10–12 from the tap. The first stage where evidence is lost for B is **stage 8/9 (retrieval from a copied profile)** for 11 of 12; for H6-B4 the evidence reached the model and the answer was still wrong (reasoning/format, not retrieval).

## 7. How original Hermes recovers the information

- Persistent memory: `MEMORY.md` ≈ 128 bytes (nothing useful), so the system prompt carries no facts. Native memory is not the mechanism.
- The model finds the tool through `tool_search` / `tool_describe` / `tool_call`, then calls **`session_search`** (`tools/session_search_tool.py`) 2.94 times per question on average (43 of 48 questions used it), with `limit=10, detail="full"` and often 2–3 differently phrased queries per question (e.g. `"media-store"` as a phrase, `media-store staging region port replicas db_pool_size`).
- `session_search` runs FTS5 over `state.db` messages with sanitization (`hermes_state_search.py:817`), BM25 ranking, implicit AND with an OR fallback (`:877`), lineage de-duplication and excludes the live lineage, returning matched message windows. Gold reached the model through tool results for 30/43 questions; complete evidence for 26/43.
- Cost: median 126 k tokens/question (vs 69 k for B) because it pays for several searches and large results; that is the price of retrieval working.

Implementation differences responsible for the gap: (1) A's only retrieval path (transcript FTS) works on a cloned profile because `state.db` is path independent, B's primary path (memd) is path-keyed; (2) A's history search is a real search, B's is a substring match (D2); (3) A has no useful memory to lean on, so it searches on every question instead of answering from a snapshot.

## 8. Controlled live diagnostics (H3, 8 questions, no new scoring claim)

Same preserved H3 B profile; the only change is where the question runs. Pristine profile restored over the ingestion path before each question. Not a benchmark: one history, one run, 8 questions.

| Configuration | A1 | A3 | A4 | B1 | B2 | B3 | B4 | B5 | correct | tokens (k) |
|---|---|---|---|---|---|---|---|---|---|---|
| A original Hermes (rep 1, as run) | ✓ (1.00) | ✗ | ✓ (0.50) | ✓ (1.00) | ✗ (0.75) | ✓ (1.00) | ✓ (1.00) | ✓ | 6/8 | 1079 |
| B as run in rep 1 (profile cloned) | ✗ (0.25) | ✗ | ✗ (0.00) | ✗ (0.00) | ✗ (1.00) | ✗ (0.00) | ✗ (0.00) | ✓ | 1/8 | 709 |
| B, same path (only the harness defect removed) | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✗ (1.00) | ✓ | 2/8 | 514 |
| B, same path + Hermes FTS5 history | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✓ (1.00) | ✓ | 3/8 | 612 |
| B, same path + FTS5 history, live session excluded after a 20-row scan (flawed: live-session rows fill the scan) | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✓ (1.00) | ✓ | 3/8 | 618 |
| B, same path + FTS5 history, live session excluded after a 100-row scan | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✓ (1.00) | ✓ | 3/8 | 581 |

Cell = pass/fail (fraction of gold tokens that reached the main model; blank = no gold tokens).

† H3-A1 in the last row passed in the harness but is counted as a failure here: the agent found the answer by running `search_files` over the profile directory on disk (`…/B-H3-r1/base/pending/memory/*.json`), not through memory or history. This is a diagnostic-only leak (the profile was placed at a discoverable path); the rep-1 scored rows have `private_path_access=False` for every row of both arms.


Reading:
- Removing **D1 alone** moves B from 1/8 to 2/8 (B1 is now answered from the startup snapshot with no tool call; B5 abstention was already right).
- Hermes' FTS5 search in place of the substring `history` adds B4 (3/8). Excluding the live session after a 20-row scan changes nothing, because the agent's own earlier tool results fill those 20 rows (the model's `Project Ripple kickoff` history query returned `[]`); a 100-row scan gives the same 3/8 once the leaked A1 pass (†) is discounted.
- Original Hermes (`session_search`) reaches 6/8 on the same history, so the gap is not closed by D1 + D2: 3 questions remain unexplained or only partly explained.
  - **A3** (exhaustive count over many service records): single `top_k=10` recall, answer `0` (D3). Original Hermes also fails A3 here (1/6 overall), so this is a shared aggregation weakness, not B-specific.
  - **A4** (knowledge update, `#platform-pager`): the gold statement was never written to memory (D4) and every recall returned noise.
  - **B2** (sum of four logged-hours statements): answered `7` from a partial snapshot without any tool call (D5; 1 of 4 facts reached the model).
  - **B3** (kickoff date): the kickoff statement is not in the store (D4); the patched FTS history still returned `[]` for the model's queries although an offline FTS query found both dates — **unexplained**; my patched variant is a weaker proxy for the real `session_search` (no lineage logic, raw snippets), so this is not evidence that Hermes-style history cannot recover it.
- Limitations: one history, one run per cell; FTS variants patch only the profile-local plugin copy (the repository is untouched). The gold-evidence upper bound and the no-prefetch / no-snapshot ablations were **not** run: the offline evidence already identifies D1/D2 and they would add tokens without changing the diagnosis.

## 9. Premature abstention (33 of 42 answerable questions)

Hypothesis tested: optimizations that reduce memory calls made the agent under-search. Finding:
- The agent *did* search: 47/48 questions called `memd_memory`; 38 also called `history`. It abstained because every call returned `[]` (D1, D2), then stopped after one or two tries — reasonable behaviour given the tool results.
- Tool guidance does matter in one verified case: the sole-tool description (`hermes_bridge.py:600-617`) says the startup list "already holds every saved durable fact: answer from it without calling anything" and to search history "only if recall finds nothing". With the path fixed, H3-B2 answered from a partial snapshot (`7`, 1 of 4 facts) without any search; H3-B1/B4 correctly answered from the snapshot with no calls (fewer tokens: 37 k vs 126 k).
- Not supported: the description did not discourage the first recall; context budget (`normal` = 1,000 tokens) kept the gold record in every replayed case.
So premature abstention is **primarily a symptom of D1/D2**; D5 is a secondary, narrower risk (answering confidently from a snapshot the model cannot know is incomplete).

## 10. OOLONG (9/18 vs 3/18) — same root cause?

Per task (rep 1–3 of the 360-run benchmark): O1 A2 vs B0, O2 A3 vs B0, O3 A0 vs B1, O4 A2 vs B2, O5 0 vs 0, O6 A2 vs B0.
- **O1–O4 are single-session file tasks** (data file in the workspace, no memory involved); they account for 4 of the 6-point gap. D1/D2 do not apply; the cause is not established here (needs its own trace analysis; not examined).
- **O5/O6 are cross-session memory tasks** run in one persistent home (no clone), so D1 does not apply. O5 B called `memd_memory` 17 times and ended `Unable to determine`; O6 B returned 136. These are consistent with D2 (substring history) and D3 (top-k cap) — **hypothesis, not verified per trace** (the old run did not preserve memd traces).
- Single-fact retrieval (B1/B4-type) and exhaustive aggregation (A3, O5, O6) are different failure classes: the former is fixed by D1/D2; the latter additionally needs retrieval that collects all matching records (`top_k` is hard-capped at 10 per namespace even with `detail="exhaustive"`, `hermes_bridge.py:217,559-560`). Verified live on H3-A3 (one recall, answered `0`).

## 11. Proposed fixes and expected impact (none implemented)

| Fix | Defect | Accuracy | Tokens | RAM |
|---|---|---|---|---|
| Run questions at the ingestion path + canary recall (harness) | D1 | restores the intended measurement; re-run B static | none | none |
| Profile UUID instead of path-derived namespace + adopt orphan namespaces | D1 | prevents silent loss on copy/move/restore | none | none |
| `history` → `SessionDB.search_messages` / `session_search` semantics, live session excluded | D2 | largest remaining recoverable gap (36/43 questions need transcripts) | +≤8 k chars per call | none |
| Make `detail="exhaustive"` raise `k` (and re-rank merged namespaces by score) | D3 | aggregation / OOLONG-type tasks | + recall result size | negligible |
| Snapshot completeness marker or softer "without calling anything" wording | D5 | removes confident answers from partial snapshots | slightly more calls | none |
| Tolerate "and" in `set`/`list` scoring (scorer change only after a new freeze) | D6 | none in rep 1 | none | none |
| Re-run the 2 suspension timeouts | D7 | n/a | 2 questions | none |

## 12. Files

`benchmarks/memory_architecture/rca/`: `common.py`, `memd_probe.py`, `clone_test.py`, `trace_funnel.py`, `history_search_compare.py`, `offline_ranks.py`, `funnel.py`, `b1_b4_pipeline.py` (+ `.csv`), `rescore_sensitivity.py`, `live_diag.py`, `live_summary.py`. Live-diagnostic rows/traces: `results/rca-live-*/`. Paused rep 2 rows: `results/rep2-*` (resumable with the original commands).
