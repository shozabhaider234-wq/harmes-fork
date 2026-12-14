# Decoupled persistent memory storage: design and evaluation

Branch `memd/decoupled-storage` (commit `3eee38b843`, based on `72d3d0c539`; rollback checkpoint is the frozen architecture `a59ebfd243`, tag `decoupled-storage-base` marks the base). Status: **adopted as the final Team A configuration after the reliability validation in sections 14 and 15** (the sections up to 13 are the original evaluation and are kept as written; where section 14 corrects them it says so). The frozen architecture `a59ebfd243` (tag `team-a-frozen-a59ebfd243`) remains the rollback.

## 1. Previous architecture and its limits

Semantic memory had one tier. Every saved fact counted against the startup budget (2,200 chars memory, 1,375 chars user) and every fact was a candidate for the startup snapshot (1,500 tokens). Consequences observed in the capacity investigation:

- When the budget filled, background-review additions were **parked** as `memory full:` proposals and no longer reachable by search (frozen arm: 191 parked proposals over 8 ingested histories).
- Replace/remove on a full store was rejected (offline test: frozen layout accepted 0/10 mutations at 100 records).
- The snapshot was "partial" past roughly 23 facts, which can drop the single-tool surface.
- Raising the cap (capacity x2) did not remove the limit: it parked 358 proposals and 2 of 8 histories lost the single tool (snapshot up to 1,499 tokens).

## 2. Architecture

```
          write (tool or reviewer reconcile)
                      |
              tier_policy.tier_for()            deterministic, no LLM
             /                      \
     standing                      retrievable        (same table, same record,
 (metadata.tier absent/"standing")  (metadata.tier="retrievable")   tier = payload metadata only)
   - counts vs 2,200/1,375 chars     - counts only vs total storage limit
   - listed in startup snapshot      - never listed at startup
   - searchable                      - searchable: prefetch, hybrid recall, memd_memory,
                                       reviewer candidates, paged list, source/provenance
```

Tier change is a metadata update on the same record ID (test: ID and `created_at` preserved). There are no duplicate copies. Dedupe, correction and reconcile search both tiers (view fallback standing, retrievable, episodic).

## 3. Exact changes

| File | Change |
|---|---|
| `memd/crates/memcore/src/native.rs` | `NativeEdit.total_limit`; `Slot.standing` read from `$.metadata.tier`; standing limit checked only when a standing add/replace touches it, total limit on any semantic touch; replace with `metadata.tier` moves the tier in place; outcome carries `retrievable`, `total_chars` |
| `memd/crates/memcore/src/snapshot.rs` | skips retrievable records and counts them |
| `memd/clients/python/tier_policy.py` (new) | deterministic tier rule |
| `memd/clients/python/native_store.py` | tier on writes, overflow retry as retrievable (`stored_as: "retrievable"`), tier-view fallback for lookups, `total_limit` plumbing |
| `memd/clients/python/hermes_bridge.py` | reads `decoupled_storage`, `semantic_storage_chars` (default 200,000), `user_storage_chars` (default 100,000) |
| `memd/clients/python/initial_context.py` | snapshot lists standing only; "Complete" refers to standing facts and adds "N more saved facts are not listed; find them with memd_memory.recall."; `list_only` presentation withheld when retrievable facts exist; single `memd_memory` tool kept; receipt has `retrievable_count`. `_eligible` unchanged (prefetch still sees retrievable) |
| `memd/scripts/migrate_overflow.py` (new) | migration/rollback, section 7 |

Untouched, per the spec: Rust embedding model, INT8 quantization, hybrid ranking, profile identity, ranked FTS5 history, lean evaluator, single-call reconciliation, procedural learning, capacity-loop guard, durable scheduling. The broad review selector stays off.

Config (all in `memd.json`, off by default): `decoupled_storage: true`, `semantic_storage_chars`, `user_storage_chars`. Budgets that remain independent and unchanged: startup snapshot 1,500 tokens (partial 800), standing 2,200/1,375 chars, episodic limit unchanged. Prefetch and explicit-retrieval budgets are the existing ones.

## 4. Standing selection policy

Order: explicit `metadata.tier`, then `pinned`; episodic records and content mentioning secret/credential/token are retrievable; `target == user` is standing; `importance >= 0.8` is standing; content matching a durable-cue regex (prefer, always, never, must, from now on, policy, constraint, convention, ...) is standing; everything else is retrievable. Same input gives the same tier, so the snapshot is byte-stable for the prompt cache. Promotion/demotion is the metadata operation above; new facts are not auto-promoted.

**Observed consequence:** on this workload nearly everything lands retrievable (1 of 412 records standing in rep 1, 2 of 807 over both reps), because the notes-style facts carry no durable cue. The decoupled arm therefore behaved as "empty startup list, everything via prefetch/recall". That is a property of the policy and workload, not necessarily of the idea.

## 5. Snapshot completeness semantics

"Complete" now means the **standing** set is fully listed, not that the DB is supplied; the status line says how many more saved facts exist. A partial standing snapshot is still labelled partial. The single tool stays regardless of retrievable count. Updates and deletions of targets outside the snapshot resolve by text through the tier-view fallback.

## 6. Overflow handling

Capacity-only overflow (a write that fits total storage but not the standing budget) is stored as retrievable with provenance, instead of being parked. `full` now means total storage is exhausted. Genuine approvals, conflicts and invalid operations are unchanged. Measured: decoupled parked 0 proposals vs 191 (frozen) and 358 (x2).

## 7. Migration and rollback

`memd/scripts/migrate_overflow.py`: dry run by default. Only proposals with `origin == background_review`, summary starting `memory full:` and `action == add` are capacity overflow. `--apply` backs up `pending/memory` to `pending/memory.backup-<stamp>`, stores each as a retrievable record, moves the file to `pending/migrated/`, writes a ledger. `--rollback LEDGER` removes the created records and restores the files. Genuine approvals and replace/remove proposals are never touched. Covered by a test.

## 8. Tests

- New: `memd/tests/test_decoupled_storage.py`, 10 tests, all pass (overflow stored/searchable/not listed; standing overflow becomes retrievable; snapshot standing-only, <=1,500 tokens, single tool, deterministic; correct/dedupe across tiers; tier change keeps record; total limit; default config unchanged; reconcile overflow retrievable; isolation; migration + rollback).
- Rust `cargo test`: 22 + 16 + 3 passed.
- Full `memd/tests`: 261 passed, 7 skipped, **1 failed**: `test_write_checks.py::test_repeat_correction_conflict_and_event_are_told_apart`. **Pre-existing**: it fails identically on the frozen daemon and in a clean worktree of the base tag.
- Not covered by a dedicated unit test: profile clone/restore with decoupled storage. It was exercised end to end instead: every live evaluation question ran in a clone of the ingested decoupled profile, and the RAM test copied profiles. Paged enumeration, unrelated-task context and capacity-loop protection were exercised by the live run (E control: no memory calls, no extra context) but have no new dedicated tests. This is a gap.

## 9. Offline scalability (real daemon, INT8 model)

`rca/storage_scaling.json`. These ran while live benchmarks shared the machine, so latencies are inflated; the 50,000 row is the most affected.

| Records | Layout | DB MB | Daemon RSS MB | Retrieval p50 ms | recall@5 | Snapshot tokens | Standing list complete | Mutations accepted |
|---:|---|---:|---:|---:|---:|---:|---|---|
| 100 | frozen | 1.8 | 71.1 | 12.3 | 0.95 | 800 | no | 0/10 |
| 100 | decoupled | 1.8 | 71.0 | 13.1 | 0.95 | 420 | yes | 10/10 |
| 1,000 | frozen | 2.8 | 73.4 | 43.0 | 1.0 | 793 | no | 0/10 |
| 1,000 | decoupled | 2.9 | 72.3 | 35.5 | 1.0 | 422 | yes | 10/10 |
| 10,000 | frozen | 27.8 | 75.9 | 294.9 | 1.0 | 799 | no | 0/10 |
| 10,000 | decoupled | 29.1 | 76.9 | 297.8 | 1.0 | 422 | yes | 0/10 |
| 50,000 | frozen | 137.1 | 58.2 | 2,393.7 | 1.0 | 800 | no | 0/10 |
| 50,000 | decoupled | 146.2 | 55.9 | 2,459.0 | 1.0 | 422 | yes | 0/10 |

Reading: the snapshot stays at ~420 tokens and complete for decoupled at every size; frozen is stuck at the 800-token partial snapshot. Retrieval cost grows roughly linearly with record count in both layouts, so tiering does not make search faster or slower (about 2.4 s per query at 50,000 in this contaminated measurement). Reviewer candidates stay bounded (26 to 28 returned at every size). The 0/10 mutations at 10,000+ for decoupled are probably the 200,000-character total storage cap (those stores hold far more than that); I did not run a variant with a raised cap to confirm, so treat that explanation as unverified.

## 10. Live results

Design: four matched arms, same model (`gpt-6-luna`, `openai-codex`): A original Hermes, B frozen, C capacity x2, D decoupled. Fresh held-out workload (`world_decoupled.build_heldout6`): 4 histories (2 small, 2 medium; seeds 2601-2604), 6 scored objectives each (A retrieval, B update, C multi-session, D retention, E unrelated control, F repeated use, the last asked in a later chained session after a warm-up). 24 scored objectives per arm per repetition, 2 repetitions: **192 scored executions**. The two repetitions share the same histories, so they are not independent samples; bootstrap resamples (history, repetition) clusters (8). Full tables: `rca/decoupled_summary.txt`.

### Overall (both repetitions, 48 objectives per arm)

| Metric | Original | Frozen | Capacity x2 | Decoupled |
|---|---:|---:|---:|---:|
| Correct | 35/48 (72.9%) | 41/48 (85.4%) | 43/48 (89.6%) | 43/48 (89.6%) |
| Ingestion tokens | 3,397,998 | 4,369,441 | 4,261,781 | 4,265,590 |
| Evaluation tokens (incl. warm-ups) | 5,693,889 | 5,610,831 | 5,363,396 | 4,462,443 |
| Total tokens | 9,091,887 | 9,980,272 | 9,625,177 | 8,728,033 |
| Tokens per attempted task | 189,414 | 207,922 | 200,524 | 181,834 |
| Tokens per success | 259,768 | 243,421 | 223,841 | 202,977 |
| Successes per million tokens | 3.85 | 4.11 | 4.47 | 4.93 |
| Incorrect abstentions | 7 | 4 | 0 | 2 |
| Historical-search calls (eval) | 121 | 0 | 0 | 0 |
| Memory-tool calls (eval) | 1 | 127 | 127 | 87 |

### By workload type (correct/attempted; evaluation tokens per objective)

| Type | Original | Frozen | Capacity x2 | Decoupled |
|---|---|---|---|---|
| A retrieval | 6/8; 180k | 7/8; 183k | 7/8; 144k | 7/8; 145k |
| B update | 5/8; 82k | 7/8; 101k | 7/8; 87k | 8/8; 68k |
| C multi-session | 1/8; 152k | 3/8; 141k | 5/8; 133k | 4/8; 111k |
| D retention | 7/8; 88k | 8/8; 75k | 8/8; 87k | 8/8; 63k |
| E control | 8/8; 73k | 8/8; 78k | 8/8; 81k | 8/8; 75k |
| F repeated use | 8/8; 137k | 8/8; 123k | 8/8; 138k | 8/8; 95k |

### By history size (correct/attempted; total tokens per objective incl. ingestion share)

| Size | Original | Frozen | Capacity x2 | Decoupled |
|---|---|---|---|---|
| small | 21/24; 174k | 21/24; 183k | 23/24; 171k | 22/24; 149k |
| medium | 14/24; 205k | 20/24; 233k | 20/24; 230k | 21/24; 215k |

### Memory behaviour

| Metric | Frozen | Capacity x2 | Decoupled |
|---|---:|---:|---:|
| Semantic records stored | 191 | 275 | 807 |
| Standing / retrievable | 191 / 0 | 275 / 0 | 2 / 805 |
| Capacity-overflow proposals parked | 191 | 358 | 0 |
| Duplicates | 0 | 0 | 0 |
| Startup snapshot tokens mean / max | 550 / 972 | 622 / 1,499 | 282 / 307 |
| Histories keeping the single tool | 8/8 | 6/8 | 8/8 |
| Prefetch-injected evaluation requests | 29 | 64 | 151 |
| Gold facts present in store (substring) | 66/112 | 61/112 | 66/112 |
| Gold evidence reaching the model (mean recall) | 0.97 | 0.96 | 0.94 |
| Review tokens per ingested history | 36.6k | 40.2k | 42.2k |
| DB bytes per profile | 60.8M | 59.5M | 59.6M |

### Paired differences (cluster bootstrap, 8 clusters, 10,000 resamples; 95% intervals)

| Pair | Accuracy | Total tokens/objective | Tokens/success |
|---|---|---|---|
| Decoupled - Frozen | +4.2% [-4.2, +12.5] | -26,131 [-46,410, -2,794] | -40,789 [-74,871, -12,945] |
| Decoupled - Capacity x2 | -0.1% [-8.3, +8.3] | -18,703 [-35,471, -4,194] | -20,706 [-51,004, +7,088] |
| Capacity x2 - Frozen | +4.1% [-4.2, +14.6] | -7,332 [-24,586, +9,958] | -19,806 [-54,343, +8,636] |
| Decoupled - Original | +16.7% [+4.2, +27.1] | -7,514 [-27,665, +12,321] | -58,616 [-101,155, -24,572] |
| Frozen - Original | +12.4% [0.0, +25.0] | +18,574 [+5,881, +34,590] | -17,189 [-70,830, +26,047] |

Discordant objectives: decoupled vs frozen 4/2 of 48; decoupled vs capacity x2 2/2; capacity x2 vs frozen 5/3. These are single-digit counts.

### Decoupled failures (5 of 48 scored)

U2-B2 (rep 1 and 2) and U3-B2 (rep 1 and 2): the multi-session objective, gold recall 0.5, i.e. only half the needed evidence reached the model. U3-A1 rep 1: all gold evidence retrieved (recall 1.0) but the answer was wrong (154,899 tokens, the most expensive failure). The multi-session category is where every arm loses most (decoupled 4/8, capacity x2 5/8, frozen 3/8, original 1/8).

### Token accounting

Ingestion and evaluation tokens are separate rows. Ingestion totals come from the usage tap and are cross-checked against the cumulative ingest-final rows (they match exactly in every arm); per-session rows are not summed with cumulative rows. Evaluation includes the warm-up sessions of F objectives (charged to the scored objective). Tokens per success divide total (ingestion + evaluation) tokens by correct objectives.

### RAM (agent processes + memd daemons; `results/ram_scale.json`; U3 profile, same question)

| N | Topology | Original MB | Frozen MB | Decoupled MB |
|---:|---|---:|---:|---:|
| 1 | isolated | 277 | 420 | 423 |
| 5 | isolated | 1,375 | 2,005 | 2,070 |
| 10 | isolated | 2,629 | 4,088 | 4,112 |
| 5 | shared daemon | 1,416 | 1,448 | 1,402 |
| 10 | shared daemon | 2,425 | 2,608 | 2,623 |

Decoupled RAM equals frozen within about 1 to 3%. The extra over original is the daemon (~70 MB each when isolated) plus the larger agent footprint. Caveat: in the shared runs not every agent wrote an answer (decoupled N=5: 4 of 5; N=10: original 8, frozen 9, decoupled 9 of 10), so those RSS numbers cover slightly fewer finished agents; I did not investigate why. Peak RAM from the live runs (agent + daemon) was 302/451/466 MB for original/frozen/decoupled in rep 1.

## 11. Answers to the nine questions

1. **Improved accuracy?** Over frozen: nominally yes (89.6% vs 85.4%) but not demonstrated; the interval spans zero. Over original: yes (+16.7 points, interval above zero).
2. **Reduced absolute tokens?** Yes, per objective vs frozen (-26k, interval excludes zero), driven mainly by evaluation tokens (4.46M vs 5.61M). Total tokens fell 12.5% vs frozen. Ingestion tokens did not fall (4.27M vs 4.37M; review tokens rose ~15%).
3. **Reduced tokens per success?** Yes vs frozen (-41k, interval excludes zero) and vs original (-59k). Vs capacity x2 the 21k reduction is not distinguishable from zero.
4. **Fewer history searches?** No change to report: both memory arms already made 0 session-history searches (original: 121). Memory-tool calls dropped to 87 vs 127.
5. **Startup bounded?** Yes: 282 tokens mean, 307 max, and the single tool kept in 8/8 histories. Capacity x2 reached 1,499 tokens and lost the single tool in 2 of 8.
6. **Retrieval noise?** No harm detected: duplicates 0, E controls 8/8 with no memory calls, offline irrelevant-in-top-5 equal across layouts. Mean gold-evidence recall is slightly lower (0.94 vs 0.97 frozen), and three of the five failures show partial evidence, so retrieval completeness on multi-session questions is the weak spot.
7. **RAM?** No meaningful change vs frozen (table above).
8. **Better than simply increasing old capacity?** Not shown. Accuracy ties capacity x2 (89.6% each); decoupled is cheaper per objective (-19k, interval excludes zero) but the tokens-per-success interval includes zero. Qualitatively it avoids parked proposals and the snapshot growth/single-tool loss that capacity x2 shows.
9. **Replace frozen?** **Not yet. Keep the frozen architecture as the default and ship decoupled storage as experimental behind `decoupled_storage`.** The token savings are real in this data, but the workload is 4 histories (one set of cluster clusters, repeated twice), accuracy gains are within noise, one tier-policy outcome (almost nothing standing) is an unvalidated operating mode, and the multi-session category still fails. A stronger case needs more histories, a policy review of what should be standing, and the comprehensive benchmark, which remains paused.

## 12. Limitations

- 4 histories and 2 repetitions of them; intervals are wide and the repetitions are not independent.
- One model, one workload family (synthetic notes histories); the tier policy was not tuned or validated on it, and standing is almost empty.
- Offline scaling latencies were taken under load; the 10,000+ mutation rejection cause is unverified.
- Shared-daemon RAM runs had unfinished agents.
- No dedicated unit tests for clone/restore, paging, or unrelated-task context under the decoupled tier.
- One pre-existing failing test, unrelated to this change.
- A dev pilot (`results/dp-pilot`, 6/6 correct) was used for debugging only and is not evidence.

## 13. Reproduction

```powershell
$py = "benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/python.exe"
$env:MEMD_BIN = "memd/target-gnu/release/memd.exe"
# rep N, arm X (A original, B frozen; capacity: MA_MEM_CAP=2; decoupled: MA_DECOUPLED=1)
& $py -m benchmarks.memory_architecture.runner static --set heldout6 --reps 1 --concurrency 2 --arms B --stage dp1-D
& $py -m benchmarks.memory_architecture.rca.decoupled_summary dp1 dp2
& $py -m benchmarks.memory_architecture.ram_scale --arms A frozen decoupled --ns 1 5 10
& $py -m benchmarks.memory_architecture.rca.storage_scaling
```

Raw rows, manifests (`meta-static.json` with config and flags), usage taps and fixtures: `benchmarks/memory_architecture/results/dp1-*`, `dp2-*`, `ram_scale.json`; workload `world_decoupled.py`; analysis `rca/decoupled_summary.py`, `rca/storage_scaling.py`. Rollback: checkout `a59ebfd243` or leave `decoupled_storage` unset.


## 14. Final reliability validation (no new comparative benchmark)

### 14.1 Why some agents did not finish in the shared-daemon RAM test

Evidence kept in `results/ram_diag/` (per-agent exit code, finish time, output tail, `agent.log`/`errors.log` of the shared profile), `results/ram_diag_shared.json`, `results/ram_shared_warm.json`, and `rca/concurrent_attach.json`.

| Hypothesis | Finding |
|---|---|
| Provider/credential errors | **Cause of the incomplete agents.** Reproduced with the original-Hermes arm (no memd at all): shared profile, 10 agents, 8 completed twice (once in the first run, once in the diagnostic run). The two failed agents exited with code 1 after 54 to 57 s with 0 tool calls: `AuthenticationError ... 401 token expired`, `Codex OAuth refresh token is terminally invalid (... already consumed by another client)` and `PermissionError: ... home0\auth.json`. All agents of a shared profile read and rewrite one `auth.json`, and a rotating refresh token can be used by one process only. |
| Daemon contention, connection handling, timeouts, locking, embedding serialization | Not the cause. Ten processes attaching to one profile at the same instant (provider load, startup snapshot, one hybrid retrieval each; no model calls), 5 rounds over both architectures: 50 of 50 succeeded, exactly one daemon each round, slowest attach 14.1 s (`rca/concurrent_attach.py`). No agent log shows a daemon timeout or SQLite lock. |
| Host suspension, background draining | No evidence: every agent that started exited normally or with the auth error above; wall times were 115 to 260 s. |
| Benchmark runner defects | **Found and fixed, a second, separate harness defect.** The saved base profiles (`ram_base/<tag>`) were found with 11 plugin files and `memd/lib/onnxruntime.dll` missing. Agents started from them silently ran **without memory** ("Native memory store initialization failed ... could not be loaded", 0 daemons), so the diagnostic decoupled N=10 run in `ram_diag_shared.json` is invalid (10/10 answers, no daemon) and is kept only as evidence. I could not establish what removed the files (they did not disappear again during three later full runs and 15 attach rounds); `ram_scale.py` now refuses to measure a memory arm whose plugin directory is incomplete. |
| Cause of the earlier frozen N=10 (9/10) and decoupled N=5 (4/5) shared rows | Their logs were not kept. The same signature was reproduced on the arm without memd, so I attribute them to the credential race, but this is inference, not observation. |

Mitigation used for the final measurement (and the only change to the protocol): one serial warm-up request in the shared profile refreshes the token once before the N agents start (`ram_scale.py --warm`). No product code changed for this.

**Final RAM table** (U3 profile, same question; peak over the whole run of agent processes plus memd daemons; MB; every row's agents all completed):

| N | Topology | Arm | Completed | Wall s | RSS total | USS total | Daemons |
|---:|---|---|---:|---:|---:|---:|---:|
| 1 | isolated | original | 1/1 | 69 | 277 | 221 | 0 |
| 1 | isolated | frozen | 1/1 | 97 | 420 | 323 | 1 |
| 1 | isolated | decoupled | 1/1 | 85 | 423 | 326 | 1 |
| 5 | isolated | original | 5/5 | 102 | 1,375 | 1,107 | 0 |
| 5 | isolated | frozen | 5/5 | 134 | 2,005 | 1,595 | 5 |
| 5 | isolated | decoupled | 5/5 | 123 | 2,070 | 1,618 | 5 |
| 10 | isolated | original | 10/10 | 151 | 2,629 | 2,182 | 0 |
| 10 | isolated | frozen | 10/10 | 260 | 4,088 | 3,188 | 10 |
| 10 | isolated | decoupled | 10/10 | 190 | 4,112 | 3,228 | 10 |
| 5 | shared | original | 5/5 | 115 | 1,355 | 1,097 | 0 |
| 5 | shared | frozen | 5/5 | 126 | 1,397 | 1,147 | 1 |
| 5 | shared | decoupled | 5/5 | 125 | 1,375 | 1,141 | 1 |
| 10 | shared | original | 10/10 | 164 | 2,647 | 2,177 | 0 |
| 10 | shared | frozen | 10/10 | 186 | 2,709 | 2,233 | 1 |
| 10 | shared | decoupled | 10/10 | 193 | 2,724 | 2,225 | 1 |

Isolated rows come from the first run (all agents completed, memory arms with their daemons); shared rows are the warm-up runs. Windows differ with N and arm because each run lasts as long as its slowest agent; the peaks are not averages over a common window. The earlier shared rows with fewer completions (section 10) are superseded by this table. Decoupled stays within 1 to 3% of frozen at every N and topology.

### 14.2 Mutations at large stores

Raw data: `rca/storage_scaling_mutations.json` (this run, patched binary) and `rca/storage_scaling.json` (the original run, which produced the 0/10 rows). Database written directly through the daemon (bypassing the write path), so the stores start above the 200,000-character cap on purpose.

**Cause of the original 0/10.** At 10,000 records the store holds 792,045 characters and at 50,000 records 3,959,324, against the 200,000-character total cap (`semantic_storage_chars`). At 1,000 records (about 85,000 characters) the same mutations were accepted 10/10. So the rejection was the cap, not a failure of the tier logic. The rule as first written was nevertheless too strict: it refused **any** semantic edit on a store already above the cap, including a same-size replace and a removal, so such a store could never be repaired or shrunk. That is an implementation defect (a store gets above the cap through a lowered limit or an imported database), not intended enforcement. Fix: `native.rs` now refuses an edit only when it adds characters and the result is above the cap. Test: `test_total_cap_refuses_growth_but_never_blocks_shrinking_an_over_cap_store`. The 0/10 figure was measured with the old binary; the table below uses the patched one.

Attempted / accepted / rejected, 5 or 10 operations each (new daemon, decoupled layout):

| Records | Cap | Same-size replace | Longer replace | Add new | Remove |
|---:|---|---|---|---|---|
| 10,000 | production 200,000 | 10 / 10 / 0 | 5 / 0 / 5 | 5 / 0 / 5 | 5 / 5 / 0 |
| 10,000 | diagnostic 20,000,000 | 10 / 10 / 0 | 5 / 5 / 0 | 5 / 5 / 0 | 5 / 5 / 0 |
| 50,000 | production 200,000 | 10 / 10 / 0 | 5 / 0 / 5 | 5 / 0 / 5 | 5 / 5 / 0 |
| 50,000 | diagnostic 20,000,000 | 10 / 10 / 0 | 5 / 5 / 0 | 5 / 5 / 0 | 5 / 5 / 0 |

Expected capacity enforcement: the 20 rejected growth operations at the production cap (an over-cap store refuses growth). Implementation failures: none remaining; the diagnostic cap (used on throwaway profiles only, production limits unchanged) accepts all 40 of 40. One cosmetic defect remains: the rejection text for a total-cap refusal says "would put memory at 822,105/2,200 chars" and the standing "consolidation failed N times" message, which names the standing limit rather than the total cap.

Other scale figures from the same run (machine not otherwise loaded for most of it): 10,000 records: database 29.1 MB, daemon 80.7 MB, retrieval 297 ms p50, recall@5 1.0, snapshot 422 tokens and complete; 50,000 records: database 146.2 MB, daemon 93.8 MB, retrieval 1,377 ms p50, recall@5 1.0, snapshot 422 tokens and complete; reviewer candidates 28 at both sizes (bounded). This replaces the loaded-machine 50,000 figures in section 9.

### 14.3 Regression tests added

`memd/tests/test_decoupled_regression.py` (23 tests, all passing, plus the 10 of `test_decoupled_storage.py`): profile relocation and restore from a backup (retrievable memories survive both); cloning with isolated writes; one shared daemon serving two profiles and six concurrent writers (no cross-visibility); `memd_memory list` paging over both tiers (7 pages, 45 records, no repeats or gaps, `count_only` agrees); update of a retrievable memory keeps its ID and tier; removal leaves every other ID untouched; an unrelated task receives no prefetch context with 120 retrievable memories stored; the snapshot is complete for the standing set, keeps the unified tool and stays at 1,500 tokens or less with 0, 3 and 150 retrievable memories, and a partial snapshot is never labelled complete; an invalid or stale review write is never turned into a retrievable add; a pending approval is neither searchable nor touched by overflow handling; migration and rollback (existing test); decoupled storage disabled is the frozen behaviour (no tier metadata, standing limit still refuses, no "more saved facts" note); tier policy cases; the total cap refuses growth but not shrinking.

Results: `memd/tests`: **284 passed, 7 skipped, 1 failed** (the same pre-existing `test_write_checks.py::test_repeat_correction_conflict_and_event_are_told_apart`, which also fails on the base commit and on the frozen daemon). `cargo test`: 22 + 16 + 3 passed. Frozen unaffected when disabled: the whole pre-existing suite passes against the new daemon with default configuration, and the disabled-mode test above pins the behaviour.

### 14.4 Standing classification

Only 2 of 807 records were standing because the workload consists of service notes (ports, regions, owners), which are incidental by design; it contains almost no durable instructions. To test the classifier itself, I wrote 31 labelled statements first (`rca/tier_classification.py`, labels fixed before the first run): permanent user preferences, explicit persistent instructions, project-wide constraints, pinned facts (expected standing), temporary facts, incidental notes, sensitive values and an episodic record (expected retrievable). Four items are marked `edge` (the label is a judgement call).

| | Result |
|---|---|
| Clear cases (27) | 25 correct. Standing found: preferences 5/5, instructions 4/5, constraints 4/5, pinned 2/2. Retrievable kept: temporary 3/3, incidental 4/4, sensitive 2/2, episodic 1/1 |
| Misses | "Use tabs, not spaces, in Go files." (an imperative with no cue word) and "Production deploys are forbidden on Fridays." (prohibition synonym) |
| Edge cases (4) | all four classified standing (a flight time for the user target; "Today we must finish ... by 5pm"; "The nightly batch job requires 8 GB"; "defaults to the Spanish language"). The policy is lexical and cannot tell a temporary or technical use of a cue word from a durable one |

Decision: the policy is otherwise correct and was **not tuned toward more standing records**. One clear defect: the cue list included "never", "must not" and "do not" but not their ordinary written synonyms, so a durable prohibition was retrievable. The smallest correction adds `forbidden`, `prohibited`, `not allowed` and `disallowed` to the cue list (`tier_policy.py`, one line). Independent validation: 8 further statements written before the change (4 prohibitions, 4 neutral sentences containing similar words such as "allowed", "blocked", "forbade"): 8/8 correct. The bare imperative and the four edge cases are left as documented limitations: adding "use" or dropping cue words would trade one error for another and would move records into the 2,200-character standing budget without evidence of benefit. A wrongly standing record costs budget, never data: when the budget is full the write is stored as retrievable.

### 14.5 Statistical conclusions, recomputed

Section 10 bootstrapped over eight (history, repetition) clusters, which treats the two repetitions of a history as independent. There are **four distinct histories**. `rca/decoupled_summary.py` now also bootstraps over histories (repetitions kept together) and runs an exact sign-flip test over the four per-history differences.

| Pair (4 clusters, bootstrap 95% interval) | Accuracy difference | Total tokens per objective | Tokens per success |
|---|---|---|---|
| Decoupled - Frozen | +4.2% [-4.2, +12.5] | -25,929 [-40,458, -16,212] | -40,550 [-71,114, -14,462] |
| Decoupled - Capacity x2 | +0.1% [-8.3, +10.4] | -18,776 [-28,478, -5,791] | -21,137 [-58,672, +11,757] |
| Capacity x2 - Frozen | +4.1% [0.0, +12.5] | -7,345 [-26,068, +11,272] | -19,768 [-57,274, +12,297] |
| Decoupled - Original | +16.6% [0.0, +29.2] | -7,674 [-28,764, +12,139] | -60,135 [-105,264, -32,572] |

Exact sign-flip over the four histories (two-sided; with 4 histories the smallest possible p is 0.125): decoupled - frozen accuracy by history +0, +8, -8, +17 points (p = 0.75); tokens per success -20k, -84k, +0.5k, -61k (p = 0.25); decoupled - original tokens per success negative in 4 of 4 histories (p = 0.125). A percentile bootstrap over four clusters is too narrow to trust for the intervals that exclude zero. **Conclusion: no accuracy improvement over the frozen architecture is established; the token-per-success reduction versus frozen is consistent in direction (3 of 4 histories) but not statistically established; the accuracy advantage over original Hermes is directional (3 of 4 histories) with an interval that touches zero.** Section 11 answers 1, 2 and 3 should be read with this correction: "improved accuracy" is not shown, and the token reductions are estimates, not demonstrated effects.

## 15. Adoption decision

Gate: reliability checks pass and no substantial regression. Result:

| Check | Outcome |
|---|---|
| Concurrent-agent failures | explained (credential race, also without memd; harness damage); with the warm-up all 5 and 10 shared and isolated agents complete; 50 of 50 simultaneous attaches succeed with one daemon |
| Large-store mutations | explained by the 200,000-character cap, plus one implementation defect (cap refused non-growing edits) found and fixed; works with a larger diagnostic cap |
| Regression tests | 23 added, all passing; full suite shows only the pre-existing failure |
| Standing classification | correct on the clear cases; one lexical gap fixed and validated; limits documented |
| Statistics | no accuracy gain claimed; efficiency direction consistent, not established |
| Regressions | none substantial: accuracy 89.6% against 85.4% frozen (not significant), tokens lower, startup 282 tokens against 550, RAM +1 to 3% |

Decision: **decoupled storage is adopted** in the optimized Team A configuration (`memd/optimized/memd.json`: `decoupled_storage: true`, `semantic_storage_chars: 200000`, `user_storage_chars: 100000`). Unchanged: standing budgets 2,200 and 1,375 characters, startup snapshot 1,500 tokens, prefetch and retrieval budgets, lean review, FTS5 history, procedural learning, Team B's AVO. The code default stays `decoupled_storage` off, so every other profile keeps the frozen behaviour; the benchmark harness selects the final architecture with `MA_DECOUPLED=1`. Rollback: section 13 and `TEAM_A_README.md`, section 0; frozen checkpoint `a59ebfd243`, tag `team-a-frozen-a59ebfd243`; the final architecture is the commit tagged `team-a-final-decoupled`.

Remaining limitations: four histories and one model; a lexical standing policy; linear retrieval time (about 0.3 s per query at 10,000 records, about 1.4 s per query at 50,000); the total-cap rejection message still quotes the standing limit; the cause of the damaged saved profiles is unknown (detected, not explained); the multi-session objectives remain the weakest category in every arm.
