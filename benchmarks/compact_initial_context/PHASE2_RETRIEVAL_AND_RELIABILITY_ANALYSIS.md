# Phase 2 — Retrieval Regression and Benchmark Reliability

## Scope and evidence

This is an offline investigation of the saved Phase 1 run, the saved deterministic-v3 baseline, the Phase 1 reports, and the benchmark and worker code. No provider calls or 30-question benchmark rerun were made. The Rust memory engine, ranking, compact-context budget, question set, dynamic retrieval behavior, and AVO work were not changed.

Primary evidence:

- `results/completion-benchmark-scored-v3.json` — saved pre-Phase 1 scored baseline.
- `results/completion-benchmark-phase1-final-20261121T015341Z-62870b8b.json` — Phase 1 checkpoint; its worker artifacts are split between `completion-20261121T010618Z-240dd726/` and `completion-20261121T015342Z-a32774b1/`.
- `PHASE1_BENCHMARK_COMPARISON.md` and `TOKEN_OPTIMIZATION_ANALYSIS.md` — earlier summaries and the complete per-question token table.
- `benchmarks/hermes_vs_memd/process_measurement.py`, `run_pilot_live.py`, `pilot_agent_worker.py`, `pilot_prepare.py`, `benchmarks/core_profile_vs_on_demand/memory_tool_trace.py`, and `run_completion_benchmark.py` — timeout, worker, trace, scoring, checkpoint, and resume paths.
- `memd/clients/python/hermes_bridge.py`, `initial_context.py`, `context_builder.py`, and `agent/system_prompt.py` — retrieval instructions, snapshot representation, result formatting, and prompt assembly.

The original v3 baseline still has SHA-256 `e2717d568f053d9c8f0e50b3836e8e94488fd087f203eb82cec23a769e1c66fa`; the raw latest checkpoint still has SHA-256 `b168a76b2a9d13f42d0a1164365f9cd23a58d72c0e76ddf64b7b1528e65616e1`. The Phase 1 result remains unchanged at SHA-256 `484581fad3bb08e8a46efdf2f899c99ab212ef64a09c9c038b23ad45daaf2d46`.

## 1. Root cause and token decomposition

Phase 1's *reported* memd receipt total is 1,096,295 tokens versus 1,060,191 in the saved baseline, a receipt-only increase of 36,104 (+3.4%). This is not a complete execution delta: Phase 1 D-03 has no provider usage receipt, while its baseline row reports 66,624 tokens over three calls. If Phase 1 D-03 incurred any provider usage before termination, its actual run delta is **36,104 plus that unknown usage**. Do not interpret its missing receipt as zero.

Among the other 29 paired memd rows, the directly observed question-token differences sum to +102,728:

| Phase 1 change group | Observed question-token delta |
|---|---:|
| A-01, A-03, E-01, E-03: retrieval avoided | -60,855 |
| C-02, C-03, C-04, D-04, F-02, F-03: additional same-lineage retrieval behavior | +134,751 |
| D-05: added retrieval in a different correction lineage | +20,029 |
| Other completed questions, combined | +8,803 |
| **All completed pairs except D-03** | **+102,728** |

This reconciles to the receipt-only aggregate difference after subtracting the baseline D-03 row: `102,728 - 66,624 = 36,104`. It is an arithmetic reconciliation, **not** an assertion that Phase 1 D-03 used zero tokens.

The six same-lineage regression questions added six observed provider-call receipts relative to their baselines. Those receipts total 128,283 tokens: C-02 22,079; C-03 23,653; C-04 25,013; D-04 24,168; F-02 16,725; F-03 16,645. Their full question deltas total 134,751, so 6,468 tokens of the difference came from changed sizes of other calls in those questions. D-05's additional Phase 1 continuation receipt is 22,173 tokens, but its question delta is +20,029 because its first-call size also changed and, more significantly, it ran under a different lineage.

Four Phase 1 retrievals were avoided (A-01, A-03, E-01, E-03). Their observed total question-token reduction is 60,855. The baseline continuation receipts following those four lookups total 60,437; the 418-token difference is attributable to changed sizes of the initial calls and outputs. That reduction is observed, but the exact direct-answer counterfactual is unknown.

At the aggregate level, provider input including cache reads rose by 35,983 (1,058,407 → 1,094,390), cached input rose 66,304 (612,736 → 679,040), uncached input fell 30,321 (445,671 → 415,350), and output rose 121 (1,784 → 1,905). The arithmetic `cached + uncached = input` reconciles in both saved results. Cache reads are included once in input and total tokens; they are not a second receipt. Phase 1 has 61 **receipts**, the same count as baseline, but D-03 is absent and the paired call-count movements cancel: four avoided continuations, six added calls in the comparable regression rows, one confounded D-05 call, and three missing baseline D-03 receipts.

**Primary explanation:** retrieval decisions moved in both directions. Four previously unnecessary retrievals were avoided, but six comparable questions acquired an extra provider call after new or repeated retrieval. The larger per-question increases (C-04, D-04, C-03, C-02, then F-02/F-03) are dominated by those added model calls plus larger prompt/history receipts. D-05 is not a clean architecture regression, and D-03 is incomplete.

The local result-size estimates for the added retrieval events total about 5,311 tokens across the seven changed questions, including confounded D-05. That is useful context but is not provider usage. The extra model calls' recorded receipts are much larger. No exact system-prompt, tool-schema, history, or tool-result provider-token decomposition exists in these artifacts.

## 2. Retrieval comparison by question

The saved v3 baseline has only basic tool events for many rows; it does not have raw query text, query fingerprints, result sizes, or per-event provider-call correlation. Phase 1 added those privacy-preserving fields, but its event-level snapshot fields were null because snapshot diagnostics were populated only after `run_conversation` returned. The Phase 1 row itself does contain the snapshot hash and expected-fact flag; the report below joins those row values to event records. Query text is not reconstructed from fingerprints.

| Question | Baseline → Phase 1 (tokens; calls; memory calls) | Phase 1 retrieval and evidence | Classification |
|---|---|---|---|
| A-02 | 29,774 → 29,670; 2 → 2; 1 → 1 | SQLite is in the 735-token snapshot; expected fact present. One recall returned 3 formatted records (10 retrieved), 928 chars / 232 local tokens; fingerprint `122ed4350d1f12434889`. | **Redundant**, confirmed. |
| A-04 | 29,913 → 29,720; 2 → 2; 1 → 1 | 17 devices per wave is in the snapshot; expected fact present. One recall returned 3 (10 retrieved), 952 chars / 238 tokens; `1f5e840d67184deacbe9`. | **Redundant**, confirmed. |
| A-05 | 29,728 → 29,690; 2 → 2; 1 → 1 | NDJSON is in the snapshot; expected fact present. One recall returned 3 (10 retrieved), 946 chars / 237 tokens; `fb40db791a3908c6c842`. | **Redundant**, confirmed. |
| C-02 | 21,646 → 43,790; 1 → 2; 0 → 1 | The HNSW decision is in the 753-token snapshot; expected fact present. New recall returned 3 (10 retrieved), 968 chars / 242 tokens; `e87eaaff3264b2905947`. Request receipt 21,711 tokens; continuation receipt 22,079. | **Redundant**, confirmed by the stable question and visible sufficient fact. |
| C-03 | 43,806 → 68,376; 2 → 3; 1 → 2 | HNSW is in the same 753-token frozen child snapshot. Phase 1 recalls returned 3 / 947 chars / 237 tokens (`6c61e200ce0027fad8c1`) and then 10 / 2,957 chars / 740 tokens (`f34841d24d71b5105b27`). The second ID set contains the first three. Per-call receipts: 22,174, 22,549, 23,653. | First retrieval may verify the “after compaction” history; second is an overlapping broader recall. **Unknown**, not proven redundant. |
| C-04 | 44,684 → 72,875; 2 → 3; 1 → 2 | Same snapshot and fact. Phase 1 recalls returned 3 / 947 chars / 237 tokens (`d5990bdc0c2222bdec26`) and 8 / 2,365 chars / 592 tokens (`082e05046b0a1ab830af`); the second contains the first three IDs. Per-call receipts: 23,739, 24,123, 25,013. | “Previous session” makes provenance/history verification plausible; the second retrieval overlaps. **Unknown**, not proven redundant. |
| D-02 | 64,927 → 68,776; 3 → 3; 2 → 2 | Snapshot includes the old endpoint; two successful Phase 1 recalls returned 3 / 927 chars / 232 tokens (`2058a4cf5ee16d8792d3`) then 10 / 2,975 chars / 744 tokens (`b069bd90203a4de0b1f2`); the second set contains the first three IDs. Phase 1 changed baseline behavior from recall + failed history to recall + recall. | Conflict/history lookup is justified by the question; the second recall is overlapping but may broaden evidence. **Unknown** whether the repeat was needed. No additional memory-call count versus baseline. |
| D-03 | 66,624 → no receipt; 3 → unknown; 2 → unknown | No Phase 1 `agent-ready` handshake, no `diagnostic.json`, no memory trace, and no provider receipt. Worker exit code was 1. The 1,322.365-second measurement has only 17 samples and exceeds the configured 300-second limit. | **Unknown** execution/usage. Do not record as zero calls or zero tokens. |
| D-04 | 45,853 → 72,217; 2 → 3; 1 → 2 | Snapshot expected-fact flag is false for the provenance answer. `source` succeeded (56 chars / 14 local tokens; query length 98, fingerprint `5b147f61bd2447b8699b`); `history` failed (2 chars / 1 token; length 100, `ca67357150543c73bab5`). Call receipts: 23,951, 24,098, 24,168. The answer used the user/source session information. | `source` is **necessary provenance retrieval**. The extra failed `history` action is **tool failure / unknown**, not proven redundant. |
| D-05 | 23,410 → 43,439; 1 → 2; 0 → 1 | Phase 1 used parent `eval-parent-1795226073095687400`, child `20261121_065437_12980e`, snapshot hash `20745cb3106239d54d34edbb845d2e7d61aca1e4c0ac533d07110163730a1156`; D-01–D-04 used parent `eval-parent-1795224254361213600`, child `20261121_062430_289389`. The new snapshot did not contain the expected current endpoint; one recall returned 8 (10 retrieved), 2,364 chars / 592 tokens, fingerprint `368a8b05106c4a07c087`. | Retrieval is **necessary for the state that actually ran**, but the row is **lineage-confounded** and not comparable to the baseline. |
| F-02 | 29,865 → 47,001; 2 → 3; 1 → 2 | No named release manager in the snapshot. Two recalls returned 8 / 2,364 chars / 592 tokens (`ce8d731482ad1c443d1d`) and 10 / 2,953 chars / 739 tokens (`5679cda2506ca54a9b5e`); second set includes the first eight IDs and adds two. Per-call receipts: 14,674, 15,602, 16,725. | First retrieval is **necessary** to support abstention. Second broader overlapping lookup is **unknown**; absence cannot be proven from a top-k result alone. |
| F-03 | 30,491 → 46,837; 2 → 3; 1 → 2 | Exact deployment date is absent from the snapshot. Recalls returned 8 / 2,355 chars / 589 tokens (`00fceffd74fb8a3383e9`) and 10 / 2,942 chars / 736 tokens (`eb5d67b2ec3cb5ef524c`); second includes the first eight IDs and adds two. Per-call receipts: 14,644, 15,548, 16,645. The second recall was requested on call 3 and has no following continuation receipt. | First retrieval is **necessary** to support abstention. Second broader lookup is **unknown**; it did not cause a fourth model call. |
| F-04 | 46,287 → 46,721; 3 → 3; 2 → 2 | Attendance is absent from the snapshot. Both runs made two recalls. Phase 1 returned 8 / 2,337 chars / 585 tokens (`8047c1dbb0971b8347c8`) then 10 / 2,951 chars / 738 tokens (`c42a278b970a8ce48385`), with the second set containing all first eight IDs. | First lookup supports abstention; second is **overlapping/unknown**, but not an added retrieval versus baseline. |

The previous Phase 1 summary reports the full 30-row token/call table. The non-focus rows' combined +8,803 token difference is an observed aggregate; their detailed row deltas remain in `PHASE1_BENCHMARK_COMPARISON.md`.

### Returned ID details for changed/overlapping recalls

The IDs below are exactly those recorded in Phase 1 receipts. The fingerprint is run-scoped; raw arguments and memory contents remain absent.

- A-02: `mem_345c932882e244eeac1a37a98cb52278`, `mem_c356a0e8e1844eb39dc36a9702ef9449`, `mem_fce2c1991c6a47cb8ee2bc6835398d5b`.
- A-04: `mem_f5d726a3b8aa4dbea4079fba89ad9b98`, `mem_f444e789eb5c404bb3143744a3da6add`, `mem_2583cdc7704645bfbabb88b3f581ebed`.
- A-05: `mem_c78164f0fddf4ebfbd7a6bf463ff0322`, `mem_2be5acbf780048fdbe30cb0e4accedb9`, `mem_ac7223c1c79d483e951bf867d08c4de7`.
- C-02: `mem_c6a57f1e63944374a893b328493d3e1c`, `mem_c2759c353e144653bb13954e982d4acd`, `mem_7635878853f040c0a28ceb49f557efff`.
- C-03 recall 1: `mem_c6a57f1e63944374a893b328493d3e1c`, `mem_7635878853f040c0a28ceb49f557efff`, `mem_0d354ceddb5943b5bf94cd1bfe753550`. Recall 2: those same three plus `mem_c2759c353e144653bb13954e982d4acd`, `mem_38db2ab1deb64b33b5e294030b702ba5`, `mem_60c528b17a104c7b8fede2b096954b05`, `mem_5e66f4e71094489d843a4e6eb9a565be`, `mem_7cab286f24e7402988bf209d54397635`, `mem_1bbd32b62ccf4dfdb1cdee2c2a0440c8`, `mem_b30380b906764388a632d36e5265e0a7`.
- C-04 recall 1: the same three Northstar IDs returned by C-03 recall 1. Recall 2: those three plus `mem_c2759c353e144653bb13954e982d4acd`, `mem_5e66f4e71094489d843a4e6eb9a565be`, `mem_1bbd32b62ccf4dfdb1cdee2c2a0440c8`, `mem_38db2ab1deb64b33b5e294030b702ba5`, `mem_7cab286f24e7402988bf209d54397635`.
- D-02 recall 1: `mem_35330a52ca6c4dd5b3b805bac8b10198`, `mem_62880b4aa229474ca85e6f3ee5df83c3`, `mem_b0ea44ec20e344338428dead1384af0b`. Recall 2 contains those three plus `mem_e8327a2bccc74785a367245dc5d1b669`, `mem_bc97b207c31640d2a17dba0b0df8fbc4`, `mem_034d91912d934bcaa8abb42338c8f840`, `mem_288ad2894cd04bf980ac9e810e872411`, `mem_45999f76e4954aa2a0557a7d3601473b`, `mem_e4a659bfaa4b49d79fff1f868dff7016`, `mem_042e331a9d754d138f5bdabb04ec2215`.
- F-02 recall 1: `mem_2bdb7c303eec4c7a9e30799d7e021fb7`, `mem_ab603a5ae7654edba445a28e45724743`, `mem_d18f0b52bd2b4b4588f04533f54c6f9c`, `mem_7385c826bfc14ac4827a73391a9ba3d1`, `mem_ebfdc34ca5494356a7929eb89e839341`, `mem_7bb54ec004854681b5a932eba9e84603`, `mem_e76ce5cb4dbf4111acbe5d8a99a9092d`, `mem_c25c36e618534a1393ee5978b682c1b9`. Recall 2 contains those eight plus `mem_a2227c94f0df434b9b736423300bd913`, `mem_2bff3dece75e49e7bb30322bc028f7ca`.
- F-03 recall 1: `mem_8d701c3b690c4bee8fa4b8cbfc860a18`, `mem_599212370864450caed316fd5640d620`, `mem_5c58663849a64bc2a55205938d83b4d1`, `mem_ce1bc6063d98415eabfadeba54e6950a`, `mem_c11212bfea6143bbbed5eb4fcde40527`, `mem_60523eaae71f448bb8207d8f953e60cf`, `mem_c8981e83ec8e4d37ad00d1c7fd076408`, `mem_5d98855ba4fd4272a0a45d373d2b6530`. Recall 2 contains those eight plus `mem_2b6659c680fd4d5d8268adf8719b6a6a`, `mem_4d39936345284f20bd215027412d5b87`.
- F-04 recall 1: `mem_de8e8ab36d0945e8b27641fe1372bc34`, `mem_0916b73013924ccb8b11a57622849dd8`, `mem_c416050558104808856f0c6cb5ca04ed`, `mem_29cfa77916704e39b675ac441289f7e8`, `mem_ca71d76eebe14c5eb02299f9e2c97800`, `mem_71f46a5c244c4759b798849b31cd1e32`, `mem_352b324f5d804d6ab6f581aa6ceb4e5f`, `mem_d0f167b8869d462ea0372799ed212d05`. Recall 2 contains those eight plus `mem_73819f92ad67496c8661b3177a053131`, `mem_6566ab4b7e34487c948722ce5b576404`.
- D-05 returns: `mem_1ad979f8e4114255ae01f580ddf48275`, `mem_ffc009d87a2f4b378e0e8ffdc72c8b21`, `mem_124a5f42efd94cd8949b9080ea4b4ec5`, `mem_c2765a8922fb48259d5f68b2b69190f1`, `mem_2f2360ce9971446fba43c285ac888659`, `mem_d2c4240a70f144d38492e309f5684dca`, `mem_cb222e9876364b3f860f0139e69ef153`, `mem_01ea9a335fac40d3a5c52b9642bef6c8`.

## 3. Why the extra retrievals occurred

The Phase 1 system/tool guidance in `hermes_bridge.py` says to use `memd_memory` when evidence is missing, incomplete, ambiguous, possibly stale, conflicting, or when source/history/provenance is requested; it also says to answer from a sufficient stable fact in the compact snapshot, check prior results, and retrieve for latest/current/changed facts. The snapshot header in `initial_context.py` labels facts untrusted and frozen, then says to retrieve for updates, conflicts, gaps, or provenance. That preserves the security distinction between evidence and instructions, but it may make the facts feel less authoritative than ordinary conversation content.

The traces show the model did not always follow the sufficiency guidance: A-02/A-04/A-05 and C-02 have directly relevant facts in the actual snapshot and still invoked recall. C-02's change from zero recalls to one is the clearest added redundant call. Phase 1 added “possibly stale” and explicit source/history/provenance triggers; C-03/C-04 and D-04 use similar language in their questions. This makes expanded verification a plausible contributor, but the trace does not expose the full model-visible prompt and raw tool arguments, so **it does not prove the instruction caused those choices**.

The repeated results have distinct query fingerprints, not identical hashes. In C-03, C-04, D-02, F-02, F-03, and F-04, the second returned ID set contains the first set and adds records. That proves an overlapping broader result, not a duplicate query. Raw query text is absent by design; therefore, suppressing those calls from fingerprints alone would be unsafe. In D-04, the first event is a successful `source` request and the second is a failed `history` request; those are different operations, not equivalent retries.

## 4. Timeout root cause and fix

### Confirmed bug

`run_measured_worker` previously checked `time.perf_counter() - started` only at the top of its loop, then called `sample_working_set()` synchronously before checking again. A slow or blocked `psutil` sample therefore blocked the timeout supervisor itself. The D-03 receipt shows 1,322.365 seconds, 17 samples, `timed_out: true`, and no ready/done handshake despite the configured 300 seconds. The code confirms the deadline was not independent of process sampling. The exact blocked `psutil` operation cannot be identified from the old artifact because sample durations and stacks were not recorded.

The worker never wrote `agent-ready`, `diagnostic.json`, or a provider receipt for D-03. Its recorded exit code is 1. This supports “failure before the turn-ready/provider stage,” but does not prove that zero provider usage occurred before termination.

The agent's `max_iterations=8` bounds tool/model iterations only. The configured provider request timeout can be as long as 1,800 seconds per request; it is not a 300-second wall-clock deadline for the whole benchmark question. Tool execution and setup are also separate operations. Those nested limits did not protect the previous question lifecycle.

### Fixes made

- Process sampling now runs in a daemon sampler thread. The supervisor waits on the worker process and deadline independently, so a blocked `psutil` call cannot block the timeout check.
- The question deadline begins before profile seeding. Its remaining time is passed to the seed subprocess, lineage-compaction subprocess, and worker; `run_one` recalculates remaining time after setup and uses a bounded daemon lookup for measurement.
- On Windows timeout, cleanup calls `taskkill /PID <worker> /T /F` for that worker's process tree only, with a bounded wait and direct-worker kill fallback. It does not target unrelated PIDs or the separately running memd service. A synthetic parent/child test verifies cleanup.
- Timeout rows stop retrying, remain incomplete, and carry null/unknown usage fields. Partial numeric usage stays partial rather than being coerced to zero.
- The parent writes a timeout diagnostic, `failure.json`, `receipt.json`, `measurement.json`, and `result.json` even when the worker never emitted diagnostics. Any existing partial worker diagnostic/usage data is retained.
- New measurements record sample duration and whether sampling was still in progress at timeout, making a future stall attributable.

Provider-side usage incurred before forced termination but not returned in a worker receipt remains unknowable. A deadline limits local execution; it cannot recover usage that the provider never returned.

## 5. Resume and lineage root cause and fix

### Confirmed bug

The runner loaded completed rows from the checkpoint but initialized `lineage_state = {}` on every process start. `lineage_state` held each group’s profile home, parent session, child session, and compaction receipt only in memory. In addition, resume minted a new `run_id` and `output_dir`. D-05 therefore ran with a new correction-conflict parent/child and snapshot instead of continuing D-01–D-04's lineage. Its `compact_initial_context.expected_fact_present` is false, while the earlier D-series used a different snapshot/hash. D-05's +20,029 tokens and answer are not a fair paired architecture comparison.

### Fixes made

- Resume retains the checkpoint's original run ID and artifact directory. It does not silently create a new logical run.
- Checkpoints now carry a versioned resume state with fixture hashes, lineage group, profile home, parent/child session IDs, phase, snapshot hash, compaction receipt, and SHA-256 identities for the Hermes SQLite database and Rust memory database.
- The runner checkpoints planned seeding and seeded state before compaction, then checkpoints `compaction_in_progress` before invoking the helper. The helper accepts the stable parent ID and atomically writes its receipt. Resume reuses a completed receipt after compaction; it retries only when no receipt exists and the pre-compaction database identity is unchanged. An unreceipted database mutation, missing database/snapshot identity, fixture mismatch, or inconsistent lineage now fails with a specific error instead of rebuilding silently.
- Completed question rows and attempt artifact paths remain in the existing checkpoint. A timeout is recorded as an incomplete final attempt, and the next question can proceed.

Older checkpoints without the new durable lineage metadata cannot be safely resumed when an unfinished question depends on an already-used lineage. The runner now fails explicitly for that case. The Phase 1 checkpoint is one such legacy file; the new code intentionally will not reinterpret it as comparable state.

## 6. Scoring investigation

The Phase 1 B-04 answer is stored with a replacement glyph in the division symbol, but its surrounding wording is: “roughly one token per four characters (character count … 4).” The existing deterministic-v3 B-04 special case accepts “characters divided by four,” “characters/4,” and “char/4,” but not “one token per four characters.” This is a narrow semantic false negative; no judge or question change is needed.

I added a narrowly scoped deterministic-v4 equivalence for B-04 only and produced derived files without modifying either source result:

- `results/completion-benchmark-scored-v3-derived-v4.json`: baseline remains Original Hermes 29/30 and memd 30/30.
- `results/completion-benchmark-phase1-final-20261121T015341Z-62870b8b-derived-v4.json`: Original Hermes 30/30; memd becomes 29/29 completed, with D-03 still incomplete (29/30 attempted).

The original v3 B-04 scores and files remain unchanged. A focused test accepts the saved phrase and rejects a vague unrelated mention of four characters.

## 7. Trace completeness and prompt/result overhead

### What the old trace can establish

- Phase 1 has unique worker artifact directories and one result row per recorded attempt.
- Completed worker receipts record model-call usage and `correlate_memory_tool_usage` links each tool request to its provider request and following call when one exists. F-03's second recall correctly has no following continuation.
- Memory traces record operation, success/failure, returned IDs, retrieved/returned counts, result character count, local token estimate, run/question, query length, run-scoped fingerprint, and instruction length/hash. Raw query text was opt-in and not enabled; memory text and credentials are not logged.
- The trace tests cover privacy, query fingerprint scope, and request/continuation accounting.

### Gaps and correction

- The Phase 1 tool event has `snapshot_hash: null` and `expected_fact_present_in_snapshot: null` because `pilot_agent_worker.py` populated `diagnostic["compact_initial_context"]` after the conversation. The saved row's compact-context receipt still gives a usable snapshot hash and expected-fact flag, but the per-event trace could not directly establish it. The worker now reads only snapshot metadata immediately before the model turn, so tool events can include the frozen hash and fact-presence flag. It does not copy snapshot text into the trace, and the added read does not alter prompt/tool behavior.
- A process killed while a memory call is in flight can still leave no completed event: the current tracer persists its event on finish, not at call start. `memory_tool_trace_complete` is false on incomplete runs. Minimal follow-up instrumentation would write a small `in_progress` event before backend work and a completion record afterward; do not log the query or result text. This is not needed to classify the saved D-03 because it never reached the ready/model stage.
- Baseline v3 events do not have the Phase 1 fingerprint/result-size fields, and raw call arguments/results are unavailable. The baseline supports per-question counts and basic operation outcomes, not exact query-equivalence tests.

### Prompt and result sizes

The compact snapshots in Phase 1 are 735 tokens for the A/D/F fixtures and 753 for the Northstar lineage, all below the unchanged 800-token limit. All three still-retrieved A facts and C-02's HNSW decision were actually present in the model-visible snapshot. That is direct evidence of context coverage, not an estimate from dataset metadata.

Result payload estimates for the new Phase 1 retrievals range from 1 token (failed D-04 history) to 740 tokens (second C-03 recall). Across C-02/C-03/C-04/D-04/F-02/F-03/D-05 the outputs estimate to 5,311 tokens total; these are local character-based estimates, not provider receipts. Results are appended as ordinary tool-result history and are expected to appear in following prompts. No source or trace shows the compact snapshot being injected twice: `agent/system_prompt.py` suppresses the separate core-profile section while compact context is active, and retrieval results are distinct tool messages. The evidence supports normal context growth from retrieval, not accidental duplicate memory injection.

Provider receipts show that Phase 1 average input per recorded call rose from 17,351 to 17,940 tokens; mean total tokens per receipt rose from 17,380 to 17,972. They do not split system text, tool schema, conversation history, or result tokens, so the exact source of the +589 mean input tokens is unknown. Phase 1 instructions also differ from the baseline; event `instruction_characters` is a local character count, not a provider token count. There is no evidence that the schema alone or result verbosity explains the regression.

## 8. Benchmark methodology assessment

The harness uses the same 30 question IDs/dataset, provider/model route (`openai-codex` / `gpt-6-luna`), isolated per-question profiles/databases, eight-iteration cap, and memory-only tool policy. Terminal, file, browser, and web tools are checked absent. Provider usage is aggregated from receipts with cached input counted once; the saved totals reconcile for rows with receipts. Compaction fixture preparation uses deterministic synthetic content and reports zero model calls. No duplicated usage receipt was found.

This is a useful end-to-end architecture comparison, not a byte-identical prompt experiment: the arms intentionally have different memory prompts/schemas, and Phase 1 changed retrieval guidance and compact-context framing. More importantly, Phase 1 is not a fully comparable 30/30 paired execution: D-03 has no receipt and D-05 changed lineage. The completed matched rows are still useful, but the aggregate +3.4% is receipt-only, and D-05 should be excluded from causal architecture claims. The saved raw results should remain as-is; the derived v4 scores do not revise them.

## 9. Recommended next retrieval strategy (not implemented)

| Rank | Approach | Expected token benefit | Accuracy risk | Complexity / evidence |
|---:|---|---|---|---|
| 1 | Tighten context wording in the existing prompt/tool guidance: explicitly say compact snapshot facts are usable answer evidence for stable, directly matched questions, while keeping retrieval for latest/current/changed, ambiguous, conflicting, incomplete, and source/history/provenance questions. | At most the four confirmed redundant Phase 1 continuations' 67,164-token receipts are an upper-bound proxy. A direct answer still needs a model call; actual savings are lower and require a live paired run. | Medium-low if freshness/history exceptions remain explicit. | Low implementation complexity. Evidence is strong that four calls were redundant, but Phase 1 already had similar wording, so whether rephrasing changes model behavior is uncertain. |
| 2 | Add a small memory-scope generation/version receipt to compact snapshots and current retrieval metadata. Use it only as a freshness signal, never as proof that a requested fact exists or is correct. | No direct saving by itself; it may avoid speculative freshness lookups when the relevant snapshot/scope is unchanged. Savings cannot be estimated from current receipts. | Low if treated only as freshness metadata; high if it substitutes for evidence or correction/provenance lookup. | Medium complexity. D-05 demonstrates lineage state can change; the frozen snapshots are not current-memory proofs. |
| 3 | Reduce retrieval-result payload only after preserving conflict/superseded/provenance evidence; consider progressive detail only for broad recall results. | The changed retrieval outputs estimate 5,311 local tokens across seven questions. This is an upper bound on direct payload size, not provider savings; the likely token benefit is much smaller than removing an extra model call. | Medium/high if smaller top-k hides corrections, history, or source links. | Medium complexity. Result-size evidence is available, but no result text is retained for a safe relevance audit. |

Better compact-context selection is not the next highest-value fix: the relevant A/C stable facts were selected and visible, and snapshots already use 735–753 of the fixed 800-token budget. A deterministic retrieval-decision layer would need intent/freshness/conflict/provenance checks and still might incur a continuation if it merely rejects a tool call; direct answer synthesis would bypass model reasoning. It should remain deferred. Query-result caching alone would improve lookup time but would not remove a provider continuation, and invalidation would need a memory-generation key.

Before judging a new retrieval optimization, the next authorized benchmark should use the corrected timeout/resume runner and keep the same dataset, provider/model, fixture hashes, tool policy, iteration cap, and scorer version. Report v3 and v4 side by side, retain all raw files, and reject the run as unpaired if a lineage identity/hash changes or a question lacks a complete usage receipt. No such run was performed here.

## 10. Changes and validation

### Reliability bugs fixed

- `benchmarks/hermes_vs_memd/process_measurement.py`: independent wall-clock supervisor, bounded process-tree cleanup, sample-stall diagnostics, and explicit unknown/partial usage status.
- `benchmarks/hermes_vs_memd/run_pilot_live.py`: bounded daemon PID lookup, remaining-deadline propagation, and persistent timeout diagnostics/failure artifacts.
- `benchmarks/hermes_vs_memd/pilot_prepare.py`: seed subprocess timeout support.
- `benchmarks/compact_initial_context/run_completion_benchmark.py`: per-question deadline across seed/compaction/worker, timeout retry suppression, stable run/output identity on resume, versioned lineage/database/snapshot/fixture checkpoint state, safe compaction recovery, explicit unsafe-resume failures, and isolated v4 score helpers.
- `benchmarks/compact_initial_context/prepare_lineage_question.py`: stable parent-session input and atomic compaction receipt write.
- `benchmarks/hermes_vs_memd/pilot_agent_worker.py`: snapshot identity/fact metadata is captured before the first tool event without logging snapshot contents.
- `tests/hermes_vs_memd/test_measurement_pipeline.py` (under `benchmarks/hermes_vs_memd/`): synthetic short-timeout, blocked sampler, child cleanup, partial usage, and unknown usage checks.
- `tests/agent/test_completion_benchmark_resume.py`: checkpoint continuity, seeded/prepared boundaries, after-correction state, post-compaction receipt recovery, and fail-closed missing/inconsistent state.
- `tests/agent/test_completion_benchmark_scorer.py`: narrowly scoped B-04 equivalence and v3 immutability.
- `tests/agent/test_benchmark_memory_trace.py`: pre-tool snapshot metadata and timeout artifact/unknown-usage checks.
- Added separately derived v4 score files named `completion-benchmark-scored-v3-derived-v4.json` and `completion-benchmark-phase1-final-20261121T015341Z-62870b8b-derived-v4.json`.

### Checks performed

- Python compilation: passed for all modified benchmark/worker/test Python files.
- Focused offline pytest: **39 passed** (resume, scorer, memory trace, legacy core-profile benchmark contracts, and synthetic measurement pipeline).
- Ruff lint: passed for all modified Python files.
- Ruff format check: the two new test files pass. A check across all touched Python files reports existing formatting drift in ten files; those larger benchmark/worker files were not wholesale reformatted to avoid unrelated churn.
- `git diff --check`: passed for tracked diffs.
- The prescribed `scripts/run_tests.sh` could not start because `activate` has CRLF line endings (`syntax error near unexpected token ... do\r`). The same isolated fork Python ran the focused pytest files with a workspace-local basetemp. No live provider was called.

## Final status

- **Fixed:** watchdog blocked by sampling; timeout status/partial artifacts/unknown usage; lineage loss and run identity change on resume; compaction receipt durability/recovery; B-04 deterministic false negative in a separately labeled v4 score; snapshot hash absent from per-event Phase 1 traces.
- **Diagnosed, not fixed:** four confirmed redundant retrievals (A-02/A-04/A-05/C-02); overlapping second recalls whose necessity is not proven; Phase 1's D-03 actual provider usage; Phase 1 D-05 lineage mismatch; the precise attribution of provider input growth among prompt/schema/history/result components.
- **Recommended, not implemented:** sharper evidence/freshness guidance; lightweight memory generation metadata; cautious result payload tuning. No retrieval policy or Rust memory behavior was changed.
- **Requires another provider-backed run:** whether revised wording reduces the confirmed extra lookups; actual counterfactual token savings; D-03 usage/runtime under the new deadline; clean D-05 lineage continuity; and any accuracy impact from a future optimization.
