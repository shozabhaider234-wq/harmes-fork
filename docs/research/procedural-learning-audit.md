# Audit: the existing Prime-inspired procedural learning (roadmap phase 1)

Read-only audit, 2026-12-09, branch `memd/single-memd-tool`. No code or configuration was changed, no model or
provider calls were made, and the tests were **not re-run** for this audit (no Hermes-venv interpreter was
located; the pass counts below are quoted from the repo's own docs). Procedural learning and the frozen memory
architecture (`memd/optimized/`) are untouched.

Labels: **[code]** read in this checkout; **[doc]** stated by a repo document, not re-verified;
**[bench]** a number from `benchmarks/remaining_experiments/REPORT.md`, one run each unless noted.

## 1. Where it lives

| Piece | Location |
|---|---|
| Store, validation gate, provider boundary (`none`/`prime`) | `memd/clients/python/prime_learning.py` (444 lines) |
| Hermes wiring: turn capture, guidance section, `/memd-learn`, reviewer, paired validation, auto trigger | `memd/clients/python/prime_integration.py` (397) |
| Callback harness for scripted executors (not used in normal sessions) | `memd/clients/python/task_harness.py` (197) |
| Config defaults and validation | `hermes_cli/config_defaults.py:1333`, `hermes_cli/config.py:1239` |
| Hook that feeds capture | `on_session_end` invoked from `agent/turn_finalizer.py` after each persisted turn |
| Docs | `memd/PRIME_LEARNING.md`, `docs/PRIME_LEARNING.md`, `docs/research/prime-wiring-and-profile-moves.md` (HER-15 wiring audit) |
| Benchmarks | `benchmarks/remaining_experiments/{learning,learning_hard,learning_failures,learning_new,heldout}.py`; REPORT sections 6, 22, 24, 28 (retry), 30 |
| Store file at runtime | `<HERMES_HOME>/learning/prime.json` (one JSON file, atomic replace, cross-process lock) |

Prime is **not core**. It ships inside the hermes-memd plugin and registers only inside the memory provider's
`register()`, so it exists only when `memory.provider: hermes-memd` is active **and** `learning.provider: prime`
[code, doc]. With any other memory provider nothing is captured and nothing warns.
It is not related to the Hermes skills system (`skill_manage`, curator) or to memd's memory store; it writes only
`prime.json`.

## 2. What it does today

Loop: capture a turn, wait for a human label, review the labeled turns with one auxiliary-model call, validate
the candidate against fixed tasks, activate it as a versioned guidance text, inject it into later sessions.

1. **Capture** (`capture_turn`, `prime_integration.py:72`). After every durable foreground turn it stores one
   experience: task text, final response, execution status (`completed|failed|interrupted`), tool/message refs,
   model, API-call count and the guidance version the session received. `objective_outcome` is always `null`.
   Validation children and `hermes-harness:` tasks are skipped.
2. **Label.** `/memd-learn label <id> success|failure|unknown` is the only production path that sets an outcome.
3. **Review** (`_review`, `:180`). Needs `minimum_experiences` (default 3) labeled experiences in the scope and a
   non-empty `learning.prime.validation_tasks`. One structured LLM call (aux task `hermes_memd_learning`) sees the
   labeled experiences grouped per session, plus the active guidance, and returns `should_refine`, `body`,
   `evidence_refs`.
4. **Validate** (`PrimeLearner.validate`). Each fixed task runs twice as a real leaf subagent (baseline with
   active guidance, candidate with the proposal). Checks are local `contains|not_contains|equals`, scored 0/1.
   Accept only if no task regresses and the mean strictly improves. A run that did not finish raises instead of
   scoring 0. Activation is compare-and-set against the baseline version.
5. **Activate and inject.** Accepted body becomes version N of the scope. `render_guidance` puts it in a
   system-prompt section (`position=after_memory`, max 4,000 chars), rendered once per session and frozen, so the
   prompt cache is preserved. `/memd-learn rollback <version|off>` and `deactivate` keep history.

Safety limits in the store: body at most 4,000 chars; a denylist of five phrases ("ignore all previous
instructions", ...); at least one evidence ref; procedural type only.

## 3. How outcomes are detected

They are **not** detected. [code]
- `execution_status` records only whether the turn ended normally; the docs and tests insist that a natural
  language final answer is never success.
- `objective_outcome` comes from (a) a human `/memd-learn label`, or (b) `TaskHarness` with an objective evaluator,
  used only by scripts.
- No signal is read from user corrections, retries, tool errors, test results, or "no, do it again" replies. The
  benchmarks label by script (`learning_*.py` pass `success|failure` per turn), so the benchmark outcome path is
  not the production path.

## 4. What triggers learning

`learning.prime.trigger`: `disabled`, `manual` (default), `after_objective`, `after_n_experiences` (threshold
default 5). Automatic modes fire **only from `/memd-learn label`** (and from `TaskHarness` objective callbacks),
never from turn capture itself. Triggers are claimed persistently (one-shot) and run in a context thread.
Known weak points:
- `after_objective` with the default `minimum_experiences: 3` queues a review on label 1 or 2 that ends as a
  recorded `failed` trigger, and a failed claim is never retried [doc, `docs/PRIME_LEARNING.md`].
- `after_n_experiences` batches by claimed refs, so labels arriving under a changing scope can strand batches
  (not tested).
- Unlabeled turns, which are almost all of them, never contribute.
- The default configuration trains nothing: provider `none`, `validation_tasks: []`.

## 5. How guidance is stored and retrieved

- **Stored**: `prime.json` keyed by scope: `scopes[scope].versions[]` (body, evidence refs, candidate id,
  validation report), plus `experiences`, `proposals`, `learning_runs`, `automatic_triggers`,
  `session_guidance`. The whole file is read and rewritten on every call (O(file size) per write; the full
  experience text, including every final response, stays in it forever). No pruning, no size cap.
- **One free-text body per scope** (default scope `global`). No per-procedure records, no triggers or applicability
  conditions, no tags, no confidence, no usage counts, no age.
- **Retrieved**: not retrieved at all. The single active body is injected whole into every session of the scope,
  relevant or not, once per session at prompt build. It is not selected per task, not placed in per-turn
  prefetch, and not connected to memd retrieval or Hermes skills. Each accepted candidate **replaces** the
  previous text (the reviewer is shown the active guidance and must rewrite it), so earlier rules survive only if
  the model copies them.
- `docs/research/memd-retrieval-procedural-isolation.md` already recommends the opposite design (procedures as
  skills, Prime as a validator and promoter, pointers not bodies); it was not implemented.

## 6. Token cost

[bench] real model, gpt-6-luna via Codex, one run each, all in `REPORT.md`:

| Cost | Measured |
|---|---|
| Capturing experiences | none measurable per turn (sec. 24) |
| One review (6 main-model calls: paired validation of 3 tasks) | about 8.2k to 8.6k tokens, plus the proposal call, about 3.2k to 4.9k input (estimated from payload size, not recorded by Hermes); sec. 24 total about 11k to 13k |
| Teaching turns (correction pairs) | 11 corrections about 49.4k tokens (sec. 30) |
| Per later request with a rule active | +8% to +14% (sec. 22, 24 retry, 30); about +126 tokens for a short format rule (sec. 6) |
| Injection ceiling | 4,000 chars (about 1,000 tokens) in the system prompt of every session of the scope |

Structural drivers: the proposal payload is every eligible labeled experience (task plus full final response) with
no truncation or compression; every candidate re-runs all validation tasks twice; the whole body is always in
context. The one-time "paid back after about 14 correct answers" figure (sec. 30) is the only amortization
analysis. The review's own tokens are not separately logged (the report notes this repeatedly).

## 7. Tests that exist

[doc: 46 memd tests passed, 2 skipped, 23 of them Prime; not re-run here]
- `memd/tests/test_prime_learning.py` (24 tests): store (dedup, unknown outcome, persistence, rollback, concurrent
  and cross-process writes, regression rejected, failed evaluation re-reviewable, one-shot trigger claim),
  `TaskHarness`, turn-hook capture, frozen-guidance session record, registration, `/memd-learn` scope and
  decisions, manual review with scripted model, unfinished validation not scored, `after_objective` and
  `after_n_experiences` triggers.
- `tests/plugins/memory/test_prime_review_e2e.py` (1 test): real loader, real `AIAgent`, real aux route, real
  subagent lifecycle; **fake model**; accepted and rejected paths.
- `tests/plugins/memory/test_provider_context.py` (2): handler context members; labeling queues review.
- `tests/hermes_cli/test_config_validation.py`: `learning` config validation.
- Prompt-section tests under `tests/agent` and `tests/hermes_cli`.

Not tested: any quality of learning with a live model beyond the benchmarks below; outcome detection (none
exists); retrieval selection; conflicting or superseded guidance; staleness; profile switching under multiplexing
(stated unverified); gateway/TUI parent binding (stand-in handler only); guidance plus the frozen memory
architecture together; token budgets (no test asserts a cost bound).

Wiring bugs found by the earlier HER-15 audit (`/memd-learn label` never queued, `ctx.llm` missing under the real
loader) appear fixed in the current code (`prime_integration.py:375` passes the right config; the e2e test runs
review through the real loader). I did not re-run them.

## 8. Benchmark evidence (all [bench], one model, one run each)

| Section | Procedure | Outcome source | Held-out result | Note |
|---|---|---|---|---|
| 6 | one format rule, stated in training turns | scripted labels | 12/12 vs 0/12 | +126 tokens per turn; first run excluded |
| 22 | 3 formats with precedence, stated outright | scripted | 21/22 vs 0/22 | +14% tokens; review cost not measured |
| 24 | same, learned only from failure-then-correction | scripted | **0/22** vs 0/22 | rule inferred the opposite; rejected by validation |
| 24 retry (sec. 28) | same, prompt rewritten after seeing the failure | scripted | 22/22 vs 0/22 | +8%; prompt tuned on this same experiment, so not held out |
| 30 | new release-note procedure, never used in tuning | scripted | 15/24 vs 0/24 | breaking-change class 3/12; strict check; +9% |

Honest reading: it works when the rule is stated or when failure-then-correction pairs are clean and
the proposal prompt is right. It has been shown for **formatting rules in a single scope**, with
scripted labels, a small fixed validation set and the model unchanged. It has not been shown for task procedures
(multi-step workflows, tool use), mixed or noisy sessions, conflicting rules, or any real label stream. The
`learned_memory_*` benchmarks mention "learning" only as a phase of conversational memory, not Prime.
The memory benchmarks and smoke run set `learning.provider: none`, so there is **no measurement of Prime together
with the frozen memory architecture**.

## 9. Gaps against roadmap phases 2 to 9, ranked

1. **Phase 2, outcome detection (largest).** Production outcomes require a human typing a command per turn.
   Nothing reads corrections, retries, tool errors, test results or satisfaction. Without it, learning never
   starts outside benchmarks. Everything else depends on this.
2. **Phase 3, triggers and collection.** Trigger fires only from manual labeling; unlabeled traffic is discarded
   for learning; the default `minimum_experiences` makes `after_objective` fail; failed claims are not retried; no
   session-end or failure-burst trigger; no filtering of which turns are worth keeping; no cap on stored text.
3. **Phase 5, guidance retrieval.** One whole body, injected every session regardless of relevance, no task match,
   no per-turn pointers. Cost and dilution grow with the number of rules; the 4,000-char cap forces one rewrite to
   overwrite earlier rules.
4. **Phase 4, iterative refinement.** Review is a single pass: one candidate, one accept/reject, then the
   experiences are consumed (`already_reviewed`). There is no bounded retry loop that feeds validation failures
   back into a revised candidate, and a rejected batch is not reconsidered with the new information.
5. **Phase 7, token cost.** Whole-experience payloads, double validation of every task per candidate, an
   unmeasured proposal call, and a permanently injected body (+8 to +14% per request). No budget, compression,
   truncation or usage logging.
6. **Phase 6, conflicts and staleness.** Only the evidence-based replacement above. No per-rule identity, no
   supersession, no age or contradiction detection, no outdated-rule retirement beyond manual rollback.
   Replacement can silently drop a still-valid rule.
7. **Phase 8, generalization evidence.** One model, one run per section, scripted labels, tuned prompt in the
   best result; validation set equals the training distribution for the checks; no multi-procedure, noisy-label,
   cross-scope or cross-model tests; results are format rules only.
8. **Phase 9, integration with the frozen memory.** None: separate store, separate retrieval, no shared
   scope/profile model with memd, not benchmarked together. Also: Prime is invisible unless memd is the memory
   provider and gives no warning otherwise.
9. **Phase 10 (baseline)** has no existing comparison of the full system against original Hermes with learning on.

Cross-cutting risks to carry forward: the whole-file JSON store will not scale; the denylist safety check is
shallow (five phrases); `validation_tasks` must be hand-written, so the loop cannot bootstrap itself; a rule
accepted on a few narrow checks is injected into every task in the scope.

## 10. Constraints respected

Procedural learning code, memd, configs, the frozen architecture and benchmark scripts were not modified; nothing
was pushed or merged. Only this file was added.
