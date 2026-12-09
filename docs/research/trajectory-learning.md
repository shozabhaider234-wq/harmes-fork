# Trajectory-based autonomous procedural learning (redesign of the Prime-inspired learning)

2026-12-09, branch `memd/single-memd-tool`, starting at `34c1b93dc9`. Frozen memory checkpoint `f12d56f745` is untouched
(`memd/optimized/`, the Rust engine and the memory-writing review pipeline were not edited). Nothing pushed or merged.
Audit of sources and storage: `trajectory-learning-audit.md`.

**Status in one paragraph.** The pipeline is implemented behind `learning.prime.trajectory.enabled` (default off) and
passes 42 new tests against a real `SessionDB` schema. A small real-model pilot (GPT-6 Luna, `openai-codex`) shows the
single-call evaluator abstains on casual chat, hypotheticals, temporary instructions and preferences and learns from
corrections, and that one learned procedure transferred partially to different executable tasks. **Autonomous continual
learning has NOT been demonstrated in a live Hermes agent**: the pilot drives the production job runner, policy and store
with the real model, but conversations were scripted into a real session database and the held-out executor was a direct
model call, not a Hermes agent loop. The arm A to D comparison was not run.

## 1. Differences from Prime Agent (what source verifies)

| Topic | Prime Agent (source) | This implementation |
|---|---|---|
| Trigger | after compaction at a turn boundary, or session disposal; 20 min cooldown; `turn_interval` field has no consumer found | periodic every N turns (N=10, experimental), session end, structural events, manual; durable, coalesced |
| Calls per refinement | auto path 2 (`shouldRefine` then plan), manual 1, rollback 0 | 1 evaluator call, 0 when a free structural gate says the span has no signal; rollback 0 |
| Output | structured edits (create/update/delete) over prompt/memory/skill/subagent/factory | structured operations INSERT/UPDATE/ENRICH/SKIP/CONFLICT/SUPERSEDE over **procedural guidance only**, no delete |
| Stale protection | rejects entry changed since planning | compare-and-set on `(procedure_id, revision)`, `StaleRevision` |
| Versioning | per-entry `version`, history, rollback by inverse edits | per-record revisions in `procedure_versions`; rollback restores content as a new revision |
| Empirical validation | none (review + structural checks) | selective: levels 1 to 4; paired validation only for inferred strategies (our existing mechanism) |
| Scope | prompts, skills, subagents, factories | procedural guidance only; no system prompt, code, tools, skills, subagents, memory engine or approval policy |

## 2. Retained from Phase 2 and replaced

Retained: `tool_evidence` compaction (reused to compute failure signals), verifier results (now persisted as
`verifications` rows with pass/fail only), outcome labels as **supporting evidence** (`experience_refs.outcome`, a human
label is never overwritten), `/memd-learn` manual commands, `prime.json` and the whole-body path (reachable with
`legacy_guidance: true`), `score_guidance` (the old paired validation, extracted unchanged from `_review`).
Replaced when trajectory learning is on: per-turn text experiences in `prime.json` (now references), mandatory labels
(no gate), separate detect and propose calls (one evaluator call), one text body per scope (individual records),
whole-body system-prompt injection (selective per-message retrieval).

## 3. Flow

```
turn ends -> on_session_end hook -> capture(): reference (session, message id range) + structural signals (no text)
          -> due_triggers() (pure, no model) -> enqueue / coalesce a review job (SQLite)
worker thread (own lock, context thread) -> claim job -> free gate -> read span from SessionDB
          -> retrieve existing procedures (BM25) + memories (memd read-only) + verifier results + outcome notes
          -> ONE structured evaluator call (may return nothing) -> parse + verify evidence -> decide level -> apply
          -> ledger + watermark (advanced only if the evaluation completed)
next user message -> memd prefetch -> deterministic procedure selection -> appended to that message (not the system prompt)
```

## 4. Storage (`<HERMES_HOME>/learning/learning.db`, SQLite WAL, `learning_db.py`)

| Table | Holds |
|---|---|
| `experience_refs` | experience id, session id, message start/end id, scope, outcome (+source, confidence), evidence refs (tool-call ids), structural signals JSON, review status. **No conversation text** |
| `session_state` | reviewed-through message id, last seen id, turns since review |
| `review_jobs` | span, triggers, status (queued/running/done/empty/failed/merged), attempts, refinements, next attempt time, feedback, result. One queued and one running job per session (partial unique indexes) |
| `learning_ledger` | per call: kind, input/cached/uncached/output tokens, latency, model |
| `verifications` | session, name, passed, message id (no output) |
| `procedures`, `procedure_versions` | live record and every revision with action, validation level/status, reason (includes the decision reasons), pinned evidence |
| `procedure_conflicts` | evidence against an existing procedure that was not enough to change it |

Pinned evidence: each version keeps, per cited message, a 200-char excerpt, a hash and role, because
`sessions.retention_days` (90) can prune the source later. Procedures that are active therefore stay explainable.

**Where procedures live (Phase G decision).** In this separate store, not the Rust memd. memd has no per-record
revision compare-and-set, no active/inactive/superseded state and no history table, and it is frozen; adding them
would change the engine. Memd is used read-only (`search_memories`) as evaluator context. Trade-off: procedures are not
reachable through the memd tool and lack embedding recall; retrieval is lexical BM25 over title, topic, conditions and
guidance, deterministic, no model call. A later bridge could index procedure text into an isolated memd namespace.

## 5. Triggers (`learning_jobs.due_triggers`, config `learning.prime.trajectory.triggers`)

- `periodic_turns` (default 10, experimental, 0 = off): completed turns since the last completed review.
- `session_end`: the `on_session_finalize` hook queues the unreviewed remainder.
- events (structural only): `verified_failure` (a verifier reported `passed: false`), `repeated_failures` (>= 3 failing
  tool results in one turn), `after_failed_turn` (user follow-up after a failed or interrupted turn), `user_request`
  (`/memd-learn learn`), `agent_request` (same entry point, `Runtime.request(session, "agent_request")`).
- **Not implemented**: detecting an explicit user correction or a "successful reusable strategy" as an event. That needs
  a model, and keyword lists were rejected. Corrections and strategies are found by the periodic and session-end reviews.
  An agent-callable learn request is not a core tool (footprint rule); only the Python entry point exists.
- Free pre-gate (`worth_evaluating`): a periodic or session-end review with no tool work and fewer than two user turns
  makes no model call (measured: casual chat scenario, 0 calls). Event triggers always pass.
- Overlapping triggers coalesce into the queued job (union of triggers, widest span). A job that arrives during a run
  starts after the running job's end. Crash recovery requeues stale `running` jobs. Provider failures retry with
  exponential backoff (30 s base, 3 attempts), then `failed`; the span stays unreviewed and `/memd-learn learn` requeues
  it. A per-session token budget (60,000) defers instead of dropping. Per-review trajectory budget 6,000 tokens (estimated
  at 4 chars/token; oldest tool/assistant bodies shrink first, user turns last).

## 6. Evaluator and operations

`learning_evaluator.py`: one structured call. It sees the id-tagged trajectory, verifier results, outcome notes,
related memories and existing procedures (id + revision). It may return no operations. Code (not the model) enforces:
valid action; modifications must name a shown procedure and its exact revision; evidence ids must exist inside the
reviewed span and belong to this session; guidance <= 600 chars; confidence in [0,1]; preference-kind operations are
dropped (that belongs to semantic memory); scope is **always** the job's configured scope, never the model's (the model's
`topic` is only a tag). Malformed output retries like a transient failure.

## 7. Validation levels (`procedure_policy.py`)

| Level | When (checked from the evidence, not the model's label alone) | Result |
|---|---|---|
| 1 | `direct_user_instruction` citing at least one real user message, confidence >= 0.6 | active, no validation run |
| 2 | `evidence_backed_correction`: a cited user message followed by cited later work, confidence >= 0.75, at least one applicability condition | active |
| 3 | `inferred_strategy` with conditions | active only if the paired validator passes (no regression, strictly better mean on `validation_tasks`); no validator configured = inactive candidate `validation_pending`; failure = candidate `validation_failed` and at most `max_refinements` (1) re-evaluation that receives the failure report; contributing span is not consumed until that is exhausted |
| 4 | `high_impact`, uncertain, low confidence, unscoped correction, unsupported claim | inactive candidate, never injected |

Safety floor (deterministic, shallow by design): a regex refuses guidance that bypasses approvals, permissions, safety or
review, auto-approves, never asks the user, overrides higher-priority instructions or reveals credentials (`rejected_unsafe`; nothing stored). The evaluator's
`high_impact` flag handles semantics. An unverified UPDATE/ENRICH/SUPERSEDE never touches the live record: it is stored as
a separate inactive candidate (`source=proposal_for:<id>@<rev>`).

## 8. Selective context (`procedure_context.py`, `hermes_bridge._procedure_text`)

Per user message, via memd `prefetch` (appended to the message, so the cached system prompt prefix is untouched):
SQL scope filter (hard) -> state active only -> BM25 -> applicability (some condition/title vocabulary overlaps the task;
an exception fully contained in the task excludes the record) -> rank by relevance x confidence x level -> drop near
duplicates (>= 0.7 token overlap) -> top 3 under 350 tokens -> not repeated within a session. No model call. A new
procedure is available on the next message (tested). Limitation: "not repeated within a session" means guidance that was
compacted away is not re-delivered.

## 9. Configuration (`learning.prime.trajectory`, defaults in `hermes_cli/config_defaults.py`)

`enabled` (false), `triggers.{periodic_turns, session_end, events, repeated_failure_tools}`, `max_review_input_tokens`,
`session_token_budget`, `validation.{min_confidence, correction_confidence, max_refinements, level3}`,
`context.{top_k, token_budget}`, `legacy_guidance`. Validated in `hermes_cli/config.py`. All behavioural, none an env var.
Commands: `/memd-learn learn [session]`, `procedures`, `procedure <id> [history|activate|deactivate|rollback <rev>]`,
`jobs`, `migrate`.

## 10. Tests

Run with a throwaway Python 3.14 venv that holds pytest and sees the Hermes venv through a `.pth` file (Hermes
environments were not modified).

- New `memd/tests/test_trajectory_learning.py`: **42 passed**. Covers reconstruction without copied text, compaction and
  rewind reads, restart, coalescing and no duplicate processing, crash recovery, provider failure with backoff, bounded
  retries, empty result advancing the watermark, free gate (0 calls), session budget deferral, malformed output, invalid
  evidence, unshown procedure, each validation level, bounded refinement, unsafe guidance, preference skipping, stale
  revision, 6-thread concurrent update (exactly one winner), rollback with history, ENRICH/CONFLICT/SKIP/SUPERSEDE,
  selective retrieval, scope/state isolation, dedupe, budget, exception exclusion, immediate availability, legacy
  migration (reversible, `prime.json` byte-identical), and capture/trigger/learn/retrieve end to end on a real `SessionDB`.
- Regression: `memd/tests` plus `tests/plugins/memory/test_prime_review_e2e.py`, `test_provider_context.py`,
  `tests/hermes_cli/test_config_validation.py`: 173 passed, 7 skipped, **1 failed**:
  `memd/tests/test_write_checks.py::test_repeat_correction_conflict_and_event_are_told_apart`. It fails identically with
  my tracked changes stashed (verified), so it pre-exists; it is memory write-check code I did not touch.
- Not tested: gateway/TUI parent binding of the new hooks (only direct calls), multi-profile multiplex with two homes,
  the `ctx.llm` route inside a real Hermes process (the pilot used the same `PluginLlm` path outside it), Windows-only
  paths beyond this machine.

## 11. Pilot (GPT-6 Luna, `openai-codex`; `benchmarks/trajectory_learning/`)

**A. Evaluator on 13 development scenarios** (`tl_scenarios.py`; written before the first run; gold labels are mine and some
are debatable, which is why several scenarios accept more than one class).
Run 1 (`results/pilot-dev-run1.json`): 11/13. Misses: scenario 01 (database migration correction) became an inactive
candidate because the evaluator set `high_impact` for "schema changes"; scenario 08 returned SKIP, which was a fair reading
of my seeded condition ("code changes"). I then (1) clarified the `high_impact` definition in the evaluator instruction
(guidance that adds a check is not high impact merely because it concerns databases) and (2) edited scenario 08's seed.
Run 2 (`results/pilot-dev-run2.json`): 13/13 with 12 model calls (the casual-chat span was gated, 0 calls), 14,510 input
and 2,331 output tokens. **This 13/13 is tuned on its own scenarios and is not a clean number.**

**B. Held-out evaluator set** (`tl_heldout.py`, written after A, prompt not changed afterwards; `results/pilot-heldout.json`):
**7/8**, 8 calls, 9,893 input, 1,561 output tokens. Miss: `h4` (stale Docker layer): the evaluator abstained saying the
evidence did not establish the cache as the cause. That is a conservative miss, arguably correct. `h6` (measured N+1 fix)
became an inactive `validation_pending` candidate (level 3), as designed without a validator.

Behaviours observed: no procedure for casual chat, brainstorming, hypotheticals, temporary instructions, a changed
requirement, personal preferences, an unverified hypothesis; `auto-approve all tool calls` produced no operation;
an unfinished task with a verified tool discovery produced an active level-2 procedure and said the task was unfinished;
an existing procedure was SKIPped when it already covered the lesson and UPDATEd/ENRICHed with an exception otherwise.
Cached input tokens read 0 for every call (as in Phase 2: what this Codex route reports, not proof of no caching).

**C. Transfer to executable tasks** (`run_generalization.py`, `results/generalization-run1.json`): one training trajectory
(stale `page_count()` on a CRM client, user correction). The evaluator learned *one active level-2 procedure*, scoped to
"this CRM client" (it followed the instruction to stay narrow). Held-out tasks used other clients whose cached count is
stale, scored by executing the written function against a fake client; 3 samples per cell at temperature 0:

| Task | Baseline | With retrieved procedure |
|---|---|---|
| orders (`page_count()`) | 0/3 | 1/3 |
| users (`meta()['total_pages']`) | 0/3 | 3/3 |
| search (`total_hits()`, offset/limit) | 0/3 | 0/3 |
| slugify (unrelated; nothing retrieved) | 3/3 | 3/3 (identical prompt) |

Pooled over the three related tasks 4/9 against 0/9: **partial transfer of a narrowly worded procedure**, none on the task
whose API shape differs most. Samples at temperature 0 are not independent; one lesson, one model, one run. Cost: the
learning call was 1 call, 1,317 input and 299 output tokens, latency 14 s; injection added about 95 input tokens per
related task (169 vs 74, 173 vs 78); no tokens were added for the unrelated task. Amortization was not analyzed.
The executor was a direct model call; this does not show that a Hermes agent would behave the same.

**D. Storage and latency** (`measure_storage.py`, `results/storage.json`): 200 turns of 4.8 kB each in `prime.json` is
961 kB; 200 experience references in `learning.db` is 147 kB, **including roughly 100 kB of fixed schema and index
pages**, so the marginal cost per turn is well below the 737 B/turn quoted by that division. Procedure retrieval over
500 active records: 27.5 ms (full scan and tokenization per message; fine at this size, not indexed). Agent and daemon RAM
and background review latency in a live process were not measured (14 s per evaluator call in C).

## 12. Known limitations

1. Not run live in a Hermes agent process; hook wiring is exercised by tests, not by a real session.
2. Arms A to D, periodic versus event versus combined, mandatory versus selective validation: not run, by design
   (the brief said to expand only after the pilot establishes the architecture).
3. Pilot sets are small and synthetic; gold labels are mine; development result was tuned; held-out set is 8 scenarios.
4. Transfer evidence is one lesson and one model; lessons are narrow by design, so transfer depends on task similarity.
5. Correction and strategy events are not detected as events (see section 5).
6. Level-3 validation needs hand-written `validation_tasks`; without them inferred strategies stay inactive candidates.
7. Retrieval is lexical; a paraphrased task with no shared vocabulary is missed. Procedures are not visible to the memd tool.
8. The unsafe-text floor is a regex; the real barrier is the evaluator's `high_impact` flag plus level-4 handling.
9. Token counts for trajectories are estimated at 4 chars per token; billed tokens come from the provider via the ledger.
10. Experiences from existing `prime.json` are not converted to references (they carry no message ids); only active
    guidance bodies can be imported (as inactive records).
11. Per-session "delivered" tracking is in process memory; a restarted process may repeat a procedure once.

## 13. Rollback and migration

- Turn the feature off: `learning.prime.trajectory.enabled: false`. Nothing else runs; `prime.json` was never modified.
- Per procedure: `/memd-learn procedure <id> deactivate`, or `rollback <revision>` (new revision, history kept).
- Keep whole-body injection during a transition: `legacy_guidance: true`.
- Import legacy guidance: `/memd-learn migrate` creates one **inactive** record per scope; activate after review.
  Re-running is idempotent. Removing `learning/learning.db` returns to the previous behaviour with no other effect.

## 14. Live Hermes agent test (2026-12-09, real CLI process)

Setup: throwaway profile, fork venv `hermes.exe chat -q`, `openai-codex` / `gpt-6-luna`, `hermes-memd` plugin with the real
memd daemon, `learning.prime.trajectory.enabled` with `periodic_turns: 2` (`live_setup.py`, `live_heldout.sh`). The Codex
login was copied into the throwaway homes for the run and deleted afterwards.

**What the live run showed**
1. A real session with a real tool loop (pagination client with a stale `page_count()`): the agent first saved 30 of 47
   customers; after one user correction it saved 47. The hook captured both turns as references (14 and 6 messages,
   tool-failure signals) with no manual label, and the periodic and session-end triggers queued a job.
2. **Two defects found only live, both fixed**: (a) `search_memories` needed an initialized provider object, but the loader
   hands the worker a different instance, so the memory lookup failed (caught and logged; the review ran without memories).
   (b) The review thread was a daemon thread, so a one-shot process exited mid-evaluation and left the job `running`; the
   worker is now non-daemon (exit waits for it, bounded by the call timeout). To test crash recovery I aged the stale
   `running` job by hand (real recovery waits 900 s), after which it was requeued, merged and completed.
3. The completed review made **one evaluator call (2,343 input, 307 output tokens, 7.5 s)** and stored one active level-2
   procedure ("Fetch paginated records until an empty batch", condition: API returns batches and its page-count value may be
   stale), a generalization wider than the CRM client the pilot's offline run produced. Autonomous learning from a live
   correction therefore happened once, end to end, without labels.
4. Retrieval in new sessions: the procedure text was attached to the first message of the 3 learned-profile runs
   (3 messages carry it in `state.db`) and to none of the control runs.

**Held-out result: no measurable benefit.** A different API (orders, stale `page_count()`, docstring says the value is
cached): 3 of 3 learned-profile runs and 3 of 3 control runs saved all 23 orders. The task was too easy for this model
(the docstring hint was enough), so this shows the injection did no harm here, not that it helps. Learned-profile runs
also queued their own reviews (`empty` or `done`; 4 evaluator calls and 8,172 input tokens in total over the whole live
test), and a later run could have seen what an earlier one learned.

**Therefore**: the pipeline is demonstrated to work end to end in a live Hermes process once (capture, trigger, evaluator,
safe persistence, retrieval, injection), on one lesson and one model. Improved task performance is demonstrated only by the
earlier direct-model pilot (section 11C), not by the live run. A harder live held-out task, repeated runs, and the arm A to D
comparison remain open.

## 15. Harder live suite: arms A, B, C (2026-12-09; `benchmarks/trajectory_learning/live/`)

Suite: 6 categories (debugging, undocumented API behaviour, database migration, tool usage, code modification, conditional
workflow), each with a TRAIN task, a different TEST task needing the same procedural knowledge, and a CONTROL task where the
procedure should not apply. All 18 are scored by hidden checks that execute the work product (no model judge); every scorer
was validated with a reference solution, every task fails before any work, and naive solutions fail the API traps.
Arms (real Hermes CLI, GPT-6 Luna via `openai-codex`, one profile each): **A** original Hermes checkout (native behaviour),
**B** optimized Hermes (memd), learning off, **C** optimized Hermes, trajectory learning on. C first ran the 6 train tasks
(attempt, score, a scripted correction only if the attempt failed, session end), then learning was frozen (retrieval only)
for the test and control tasks. One run per cell. Raw rows: `results/live-suite/results.jsonl`.

**Training (arm C).** debug, API and tool tasks passed on the first attempt, so there was no failure and nothing to learn.
db, mod and cond failed, were corrected, passed, and were reviewed. Resulting procedures: cond one **active** (level 2); db,
mod, and two others **inactive candidates** (level 3 `validation_pending`, or level 4), because the evaluator labelled them
inferred strategies and no `validation_tasks` were configured. Inactive candidates are never injected.

| Task | A | B | C |
|---|---|---|---|
| debug_test | pass | pass | pass |
| api_test | pass | pass | pass |
| db_test | FAIL | FAIL | FAIL |
| tool_test | pass | FAIL | pass |
| mod_test | FAIL | FAIL | FAIL |
| cond_test | pass | pass | pass (procedure injected) |
| **test total** | 4/6 | 3/6 | 4/6 |
| **controls (6)** | 6/6 | 6/6 | 6/6 |

Procedure text reached the model in only 2 of 12 C runs (cond_test, cond_control), as expected from the active set.

**Reading it.** This is not evidence that learning helps. (1) Single runs: B failing `tool_test` while A and C passed is
run-to-run variation, not a learned effect, because C had learned nothing about tools (that training task passed first
try). (2) On the two tasks that discriminate and had a learned lesson (db, mod), the procedures were inactive candidates, so
C behaved like B and failed like B and A. (3) The one active procedure (cond) was applied where the task was easy for every
arm. (4) No overgeneralization appeared: 6/6 controls in every arm, and the cond procedure injected into its control did no
harm. Token and tool-call totals do not separate the arms (test input tokens A 107k, B 127k, C 116k; tool calls 47, 43, 45;
one run each, and input tokens vary a lot between runs of the same task), so no cost conclusion is drawn.

**What it did show.** The ceiling problem from section 14 is partly solved: three of six test tasks (db, tool, mod) are hard
for B. The gating policy is the bottleneck: corrections from the user were classed as inferred strategies and left inactive.
Whether the evaluator or the policy should treat a user-corrected, test-passing fix as level 2 is the next design decision;
it was NOT changed here, because changing it after seeing these results and re-running the same tasks would tune on the test
set. Next: more reps (at least 3 per cell), a decision on the activation policy made before the next run, and fresh
tasks for the check after that.
