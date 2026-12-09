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


## 16. Evidence-based activation: investigation, revised policy, fresh live suite

Checkpoint before this work: `8047c6e6c3`. Nothing in this section is a claim of successful autonomous continual learning;
the benchmark is a 3-replicate pilot and no statistical-significance claim is made.

### 16.1 Why the section-15 `db` and `mod` candidates were inactive

Reconstructed from the stored learning DB of the v1 run (`live-suite`, arm C):

| Candidate | Source trajectory | User correction? | Level / status | Exact denial reason | Cause class |
|---|---|---|---|---|---|
| Safely remove a SQLite column | first attempt: inspected table, rows, index, dependent view, migrated, `PRAGMA integrity_check` ok | **none** | 3, `validation_pending` | "inferred strategy needs a validator that is not configured" | Evaluator classification (a self-verified practice, not a correction); policy enforcement as designed |
| Verify project-wide symbol renames | first attempt: test failed after only the test was renamed, implementation updated, test passed, grep clean | **none** (self-correction) | 3, `validation_pending` | same | Evaluator classification; routine good practice |
| Remove all thousands separators (debug) | agent's own fix, multi-separator test passed | none cited | 4, `unverified` | "correction lacks a user message followed by the corrected work" | Insufficient evidence (the evaluator cited no user message because there was none) |

So the premise "user-corrected, objectively verified procedures were denied" was only half right: for db and mod there was no
user correction at all, and holding them as candidates was the intended outcome. Separately, two real integration defects
were found and fixed: (a) the evaluator saw only the reviewed span, so a correction that began in an earlier job could not
complete an earlier candidate (now: 14 earlier messages / 1500 tokens of context, and candidates are updatable and
promotable in place); (b) a later failing agent cleanup command wrongly vetoed a verified fix (now only the *last* tool
result after the verification counts).

### 16.2 Revised activation policy (no extra LLM call)

The single evaluator call now returns structured links (`attempt_ids`, `correction_ids`, `verification_ids`,
`discovery_ids`), a `generalization` (narrow/broad; missing = broad) and `verification_addresses_problem`. Deterministic
code (`procedure_policy.decide`) then checks: roles (feedback is a user message, verification is a tool result); order
(feedback after the attempt, verification after the feedback and after corrective assistant work); objective signal via
`tool_outcome` (exit code, error field, test summary; assistant prose never counts); no cited verification may be failing and
at least one must be objectively successful; the work must not end in a failing tool result; harness verifier failures; scope
conditions present; confidence floors (correction 0.75, discovery 0.8, general 0.6). Level 2 is now reachable for
(i) `evidence_backed_correction` and (ii) `observed_discovery` (a non-obvious fact observed in a tool result then used in a
later verified step, including in a successful first attempt). Broad, high-impact, uncertain, low-confidence, unverified or
conflicting items stay candidates (L4) or go to the paired validator (L3). Active procedures are never changed by an unverified
proposal. The evaluator is told it may return nothing: routine success yields no operation.

Honest limits: a *temporary* instruction or a *changed requirement* mislabelled as a correction passes every structural
check; catching it is the evaluator's job (measured below, scenarios a08/a09). `observed_discovery` verification only requires
a cited tool result observed earlier than a later verified tool result, which is weak for non-error discoveries.

### 16.3 Tests and accuracy

`memd/tests/test_activation_policy.py`: 26 labelled cases (all 12 requested categories plus tool-outcome edge cases) on the
deterministic policy: **26 cases, 0 incorrect activations, 0 incorrect rejections**; plus pipeline tests (an earlier
candidate completed by a later correction, unverified update stays inactive, active procedure untouched, fabricated
references rejected, missing generalization defaults to broad). With `test_trajectory_learning.py`: 57 passed.
Real-model evaluator, 12 scenarios (`benchmarks/trajectory_learning/tl_activation.py`, two runs): no incorrect activation in
either run; incorrect rejections: a07 (measured batching optimization, debatable gold label) both runs, a01 once (the
evaluator flagged a production index as high impact; non-deterministic). Both temporary-instruction (a08) and
changed-requirement (a09) scenarios were correctly left inactive by the evaluator.

**Post-benchmark fix (not re-benchmarked).** The fresh-suite run exposed one more policy defect: a verification set of
`{passing check, zero-match search}` was rejected because the zero-match search result is not recognisable as "ok". The rule is
now "none failing, at least one objectively ok" (two new test cases). The benchmark below ran on the policy *before* this fix,
so two of the three inactive tool candidates in 16.5 would plausibly have activated with it; that is unmeasured.

### 16.4 Fresh suite (v2) design and validation

`benchmarks/trajectory_learning/live/{suite2,reference2,run_suite2}.py`. Six procedural categories (debug, api, db, tool, mod,
cond), each with a training task, a related held-out task that needs the same procedure in a different setting, and an
unrelated control where the procedure does not apply; plus three abstention training tasks (two routine successes, one
one-time instruction). Hidden scorers were validated against reference solutions (all 21 tasks) and against incorrect
solutions. Arms: A original Hermes (baseline checkout, original memory, native learning), B optimized memory with learning
off, C optimized memory with trajectory learning on (B and C share the memory config); model `gpt-6-luna` via Codex;
**3 independent replicates**, each with fresh homes for A/B/C. Only C trains (its homes persist training state); learning is
frozen for the held-out stage; held-out/control order is rotated per task. A/B native memory directories were empty after every
replicate (no leakage). Training sessions use the correction scripted as a second user turn only when the first attempt fails.

Freeze control defect: the freeze disabled `periodic_turns` and `session_end` but not event triggers, so in replicate 1 three
`repeated_failures` review jobs ran during the held-out stage (one created an inactive candidate, two returned nothing). No
active guidance changed and nothing was injected from them, so results are unaffected, but the freeze must also disable event
triggers.

`run_suite2.py` records `pass` as the first-attempt score for training tasks; the post-correction score is
`pass_after_correction` (used below).

### 16.5 Per-lesson activation and retrieval (arm C)

Lessons are expected only for `api`, `db`, `tool`, `cond` (the training tasks where the first attempt fails or hits a
non-obvious condition). `debug`/`mod` training passed first time and are abstention-expected.

| Lesson | Rep | Discovered | Correctly classified | Active? (why) | Retrieved/injected on related held-out | Injected on control (wrong) | Held-out outcome (C) |
|---|---|---|---|---|---|---|---|
| api (capped, 503) | 0 | yes | yes | active L2 (verified correction) | yes (api_held) | yes, api_control (procedure not applicable; harmless) | FAIL (reached agent, no benefit) |
| | 1 | yes | yes | active L2, but narrowly scoped to "readings endpoint" | **no** (vocabulary mismatch with the events API) | no | pass (unattributable: B also passed, not injected) |
| | 2 | no lesson (first attempt passed; evaluator returned nothing) | n/a | none | none | none | FAIL |
| db (SQLite rebuild) | 0 | yes | yes | active L2 | yes (db_held) | also injected into mod_held and mod_control (not applicable) | pass |
| | 1 | no (migration not completed/verified in training; evaluator correctly abstained) | correct abstention | none | none | none | FAIL |
| | 2 | yes | yes | active L2 | yes (db_held) | also into mod_held and mod_control | pass |
| tool (fmtcheck cache) | 0 | yes | yes | **candidate L4**: "a cited verification is not a successful tool result" (zero-match search) | no (inactive) | none | FAIL |
| | 1 | yes | yes | active L2 | yes (tool_held) and also cond_held (not applicable) | none | pass |
| | 2 | yes | yes | **candidate L4**: same reason | no (inactive) | none | FAIL |
| cond (retention marker) | 0 | yes | yes | **candidate L4**: evaluator flagged high impact (irreversible deletion) | no | none | FAIL |
| | 1 | yes | yes | active L2 (`observed_verified`) | yes (cond_held) | none | FAIL (reached agent, no benefit; see below) |
| | 2 | no (evaluator: one-off, nothing to remember) | missed opportunity | none | none | none | FAIL |
| money rounding (debug, abstention-expected) | 1 | evaluator proposed one | n/a | candidate L4 (self-fix, no user message): correctly inactive | no | none | n/a |

Abstention tasks (routine1, routine2, temp): **no procedure, active or candidate, was created from them in any replicate**
(0 incorrect activations from abstention tasks). Active procedures created: 6 (rep 0: 2, rep 1: 3, rep 2: 1), plus 6 inactive candidates.
Incorrect activations measured against gold: 0. Missed or delayed opportunities: tool x2 (policy defect, since fixed), cond x1
(high-impact hold) and x1 (evaluator declined), api rep 2 and db rep 1 (no lesson available because the agent solved it or
failed training).

Wrong injections into controls: 3 of 18 control runs received a non-applicable procedure (api_control x1, mod_control x2; plus
mod_held x2 and cond_held x1 received a non-applicable one). The retrieval layer therefore over-matches on generic words
("migration", "cache", "API"). All of those runs passed, so no harm was measured, but this is a real precision weakness and the
reason the injected-into-control column is not zero.

### 16.6 Effectiveness and efficiency (3 reps x 6 held-out and 6 control tasks per arm)

| Metric | A | B | C |
|---|---|---|---|
| Held-out success (18 runs) | 7 | 8 | 10 |
| First-attempt success, held-out | 7 | 8 | 10 |
| Control accuracy (18 runs) | 17 | 14 | 13 |
| Tool calls (held + control) | 275 | 289 | 276 |
| Tool-error results | 68 | 65 | 61 |
| Test-stage agent input tokens (uncached) | 816,947 | 835,642 | 870,235 |
| Test-stage output tokens | 23,499 | 25,058 | 25,019 |
| Cache-read tokens | 5,177,344 | 4,999,680 | 4,955,776 |
| Injection tokens (chars/4) | 0 | 0 | about 1.7k (6,908 chars) |
| Wall time (s) | 2,675 | 2,638 | 3,003 |
| Estimated cost | not available (Codex route reports `included`, cost 0) | same | same |

Learning acquisition cost (arm C only, 3 reps): 41 evaluator calls, 114,261 input tokens, 8,862 output tokens (0 cached, 0
validation tokens, no `validation_tasks` configured), about 13% of C's test-stage uncached agent input; plus training-task
agent tokens (583,922 input, 26,741 output, 4.2M cache-read) which the baseline arms did not spend. Counting acquisition, C
used more total tokens than A and B in this pilot.

### 16.7 Reading the results

- Where the procedure reached the agent and the task was hard, it is attributable: **db_held** C 2/3 against A 0/3 and B 0/3,
  and both passing C runs had the SQLite procedure injected while the replicate with no procedure failed. That is the clearest
  effect and is still n=2 injections.
- **tool_held** C 1/3 against 0/3 and 0/3: the single pass is the replicate where the procedure was active and injected; the
  other two replicates held the same lesson as an inactive candidate because of the verification defect.
- **api_held** and **cond_held**: the procedure reached the agent in 1 run each and did not help; C's other api pass (rep 1) had
  no injection (B passed the same replicate), so it is not attributable. cond tasks are dominated by a harness effect:
  single-query mode blocks recursive deletes, so success depends on routing around the approval block, not on the lesson.
- **cond_control** A 3/3, B 1/3, C 0/3 with no procedure injected in any B/C run: a difference between the original and the
  optimized/fork configuration (probably the approval guard), not a learned effect.
- Held-out gains of C over B (10 vs 8) are therefore mostly explained by one category (db) plus one tool pass; the control
  drop for C (13 vs A 17) is not caused by injection: all five C control failures (cond 3, db 2) had no procedure injected.
- Debug, mod and tool-control tasks are near ceiling for every arm.

### 16.8 Limitations and next steps

Three replicates, one model, small n per cell; no significance claim. Single-query mode distorts the cond tasks. Retrieval
precision (non-applicable injection) and recall (narrow wording missed a different API) both need work, e.g. a
condition-aware match rather than pure BM25 on guidance text. The freeze must also disable event triggers. The tool-outcome
fix of 16.3 and the reduced inactive-candidate rate it should produce have not been benchmarked; a fresh suite would be needed
to evaluate them without tuning on this one. The high-impact hold for protective guidance ("archive before delete") is a policy
choice that costs one lesson; reviewing high-impact candidates by a user is the intended path.
