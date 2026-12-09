# Phase A audit: can experiences be reconstructed from existing storage?

2026-12-09, branch `memd/single-memd-tool`. Starting point `34c1b93dc9`. Frozen memory checkpoint `f12d56f745`.
Labels: **[code]** read in this checkout; **[ref]** read in the Prime Agent repository (source, 2026-12-09);
**[readme]** stated only by Prime's README.

## 1. What Prime Agent actually does

| Claim | Status |
|---|---|
| Auto refinement fires after a compaction at a turn boundary, or at session disposal; cooldown 20 min stamped at admission; triggers coalesced while a refinement is in flight | [ref] `pa-cli/src/print_boundary/autorefine.rs`, `pa-core/src/session_engine/refine.rs` |
| `turn_interval: 25` exists in `AutoRefineGates::default()` | [ref]; **no consumer of it was found**, so "every N turns" is not verified in Prime |
| Auto path = 2 LLM calls (cheap `shouldRefine` review, then a planning call); manual `/refine` = 1 call; rollback = 0 calls | [ref] |
| Reads the transcript tail (review 40k chars, planning 80k) plus its harness state and 20 history entries | [ref] |
| Output is structured edits `{action: create/update/delete, kind: prompt/memory/skill/subagent/factory}` with summary and rationale, **not** a rewritten body | [ref] `refinement/planner.rs`, `validate_edit` |
| Base system prompt can never be edited; stale edits (entry changed during planning) are rejected and recorded with `applied=false` | [ref] |
| Per-entry `version` (create 1, update +1), run history, rollback by inverting recorded `before` snapshots | [ref] |
| No empirical validation of a proposal before applying (no paired runs); the gate is the LLM review plus structural checks | [ref] (the 1-call prompt "prefers an empty edits array" but that is prompt guidance, not code) |
| Quality-gate, `/heartbeat`, `/autonomous`, the two papers | [readme], not checked |
| Daemon worker `refinement.rs`, the `/refine` handler, the rest of `refine.rs` | not read |

Consequences for our design: (a) structured operations with per-record versions and stale-revision rejection are the
verified Prime pattern, so we adopt them; (b) Prime's trigger is compaction/session end, not every N turns, so our
N-turn trigger is our own addition and is labelled experimental; (c) Prime has no paired validation, so our
selective validation is an addition on top, not a Prime feature; (d) Prime lets refinement edit prompts, skills and
subagents, we deliberately restrict to procedural guidance.

## 2. Our existing learning (Phase 1/2 audit still holds)

`memd/clients/python/{prime_learning,prime_integration,outcome_detection}.py`. `prime.json` stores, per turn, the full
`task_instructions`, `final_response`, tool excerpts; guidance is one text body per scope injected whole; learning needs
labelled outcomes; review is manual or label-triggered; every candidate runs paired validation. See
`procedural-learning-audit.md` and `procedural-learning-phase2-outcome-detection.md`.
`learning_failures.py` lives only under `benchmarks/remaining_experiments/` (benchmark helper, not product code).

## 3. Is the evidence already persisted? (SessionDB, `hermes_state_common.py`)

| Needed evidence | Where it already lives | Verdict |
|---|---|---|
| User objective, user feedback, corrections | `messages` rows, `role=user`, stable integer `id`, plus `message_uid` | present |
| Agent replies | `messages` `role=assistant` | present |
| Tool calls and results | `messages.tool_calls` (JSON), `role=tool` rows with `tool_call_id`, `tool_call_uid`, `tool_name` | present, full output |
| Execution failures | tool rows (content), `finish_reason`, `sessions.end_reason` | present but not normalised (no exit-code column; the existing `tool_evidence()` extractor parses it) |
| Attempt order and retries | message `id` order within a session | present |
| Compression | rows are kept: compaction sets `compacted=1`, `get_messages(include_compacted=True)`; compression **rotates** the session (`parent_session_id`, `end_reason='compression'`), `_resume_lineage_ids` / `include_ancestors=True` walk the chain | present, but a ref must carry the lineage-aware session id and a reader must use `include_compacted` |
| Rewind | rewound rows become `active=0` | present only with `include_inactive`; rewound attempts must be excluded by default |
| Resume / restart | SQLite persistence; ids stable | present |
| Objective verification results | **not persisted** anywhere in SessionDB; today only supplied by `TaskHarness` into `prime.json.verification` | **missing** |
| Whether a span was already reviewed, by whom, with what result | only inside `prime.json` (per experience) | **missing as boundary state** |
| Retention | `maintenance` auto-prunes ended sessions after `sessions.retention_days` (90) | **risk**: a reference can dangle. Evidence that justified an *active* procedure must be pinned (excerpt hash + short excerpt) |
| Episodic/semantic memory | Rust memd via `MemdClient.retrieve(query, k, scope)` | usable as retrieval signal, not as proof |
| Existing background infra | `agent/review_scheduler.py` + `agent/review_jobs.py` (durable per-profile queue) | built around the **frozen** memory-review path (`review_memory`, `review_skills`); reusing it would couple learning to the frozen pipeline, so only its design (durable job, watermark, idle scheduling, retry classification) is reused |

Not verified by running anything live: the prune/compaction behaviour was read in code, not exercised.

## 4. Decisions that follow

1. An experience is a **reference** `(session_id, message_start_id, message_end_id)` into SessionDB; text is never
   copied except short pinned excerpts for evidence that backs an active procedure (retention risk).
2. Only the missing facts are persisted: reviewed-span boundaries (watermark per session), durable review jobs,
   verification results (reference + pass/fail + name, no output), and pinned evidence excerpts.
3. Procedural records live in a **separate versioned SQLite store** (`<HERMES_HOME>/learning/learning.db`).
   Rust memd is not used for authoritative records: its scopes and entry model have no per-record revision
   compare-and-set, no state machine (active/inactive/superseded) and no history table, and it is frozen. Memd is used
   read-only as a retrieval signal for the evaluator. Trade-off: procedures are not searchable through the memd tool
   and cannot use its embedding recall; retrieval is lexical (BM25 computed over the scope's active records) plus scope and condition filters, which is
   deterministic and costs no model call.
4. Scheduler is a small durable job table in the same SQLite file, driven from the existing `on_session_end` hook
   (called per completed turn, see `agent/turn_finalizer.py`) and a session-finalize hook; own thread via
   `spawn_context_thread`; own auxiliary task `hermes_memd_learning`. The frozen memory review code is not touched.
5. Legacy `prime.json` is read, never deleted; migration only imports active guidance bodies as inactive-or-active
   legacy records and is reversible (see the report).
