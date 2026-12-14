# Phase 2: automatic outcome detection for Prime-inspired learning

2026-12-09, branch `memd/single-memd-tool`. Starting point: `docs/research/procedural-learning-audit.md` (`792cfddccd`).
Memory reference checkpoint `f12d56f745` is untouched. Nothing pushed or merged.
**This does not make Hermes learn autonomously.** It removes the need to label turns by hand. When learning starts, how
guidance is chosen, refined and retired are later phases and unchanged.

## What was built (commit `8ded0e30f1` + the follow-up commit that carries this file)

| File | Change |
|---|---|
| `memd/clients/python/outcome_detection.py` (new) | tool-evidence compaction, session-window detector, validation of model answers |
| `memd/clients/python/prime_learning.py` | `session_experiences`, `record_detection`, `record_detection_run`; `label()` also accepts `partial` and records `outcome`/`outcome_source` |
| `memd/clients/python/prime_integration.py` | `capture_turn` stores compact tool evidence (and optional `verification`); `detect_outcomes`; `_review` runs detection first; `/memd-learn detect [session]`; `partial` label; `auto_detected` experiences are eligible |
| `memd/tests/test_outcome_detection.py` (new) | 19 tests |
| `benchmarks/outcome_detection/` (new) | `scenarios.py` (24 scenarios, 39 turns), `scenarios2.py` (held-out, 15 / 24), `model.py`, `run.py`, `results/*.json` |

No Hermes core file, no memory file, no config default and no trigger policy was changed. Detection is **off** unless
`learning.prime.outcome_detection.enabled: true` (optional `min_confidence`, default 0.6).

## How it works

Integration points found: `on_session_end` runs after every persisted turn (`agent/turn_finalizer.py`) with the user
message, final reply, status and the turn's messages including tool results. `capture_turn` already stored the experience;
it now also stores a compact `evidence.tools` list (tool call id, tool, args excerpt, tool-reported status/exit code,
head+tail excerpt of the result). Session ids tie turns of one conversation together. No agent-loop change was needed.

Detection unit is **a session window**, not a turn. `detect_session` decides cheapest first:
1. A human label is never overwritten (`evaluation_status: human_labeled`); manual `/memd-learn label` still overrides detection.
2. Explicit verifier results (`verification: [{name, passed}]`, e.g. from `TaskHarness`) decide success, failure or partial
   with no model call, only while no user turn follows (a later reaction can overturn "tests pass").
3. A turn with no tool evidence, no verifier and no later user turn is `unknown` with no model call.
4. Otherwise one structured call covers every pending turn of the session and returns per turn: outcome (success, failure,
   partial, unknown), one-sentence evidence, confidence, objective id, and `feedback_on` + kind (acceptance, correction,
   requirement_change, clarification) for user reactions. Turns after the first judged one, including bare reactions, are
   judged in the same call so their links are kept.

Answers are validated: unknown ids dropped; an outcome without evidence, or below `min_confidence`, becomes `unknown`;
feedback may only point to an earlier turn. A user correction revises an earlier "success" to failure (`revised_by`,
`corrected_by`/`feedback_from` keep the relation between the failed attempt, the feedback and the corrected attempt). A
requirement change does not revise the earlier attempt. Only `success`/`failure` set `objective_outcome` (True/False),
so partial and unknown are never learning evidence. Every call is appended to `outcome_detection_runs` with input,
cached, uncached and output tokens and latency. No keyword lists are used for feedback or success.

Delayed feedback works inside a session: when new turns arrive, previously judged turns are pending again and the window is
re-judged once at the next detection. Feedback in a different session is **not** linked (not implemented).
When detection runs: inside `/memd-learn review`, or `/memd-learn detect`. New trigger policies were out of scope, so nothing
runs detection on its own at session end.

## Tests

The Hermes venv has no pytest, and Hermes environments must not be modified with pip. Resolution: a separate throwaway venv
from the same Python 3.14.7 base, with pytest installed there and the Hermes venv's `site-packages` added through a `.pth`
file; `--basetemp` pointed at the scratchpad because the default pytest temp dir is blocked in this sandbox.
`python -m pytest <files> -p no:cacheprovider --basetemp=<dir>` with that interpreter.

Result: **62 passed** (19 new outcome-detection tests, 24 existing Prime, 1 + 2 plugin e2e/context, config validation).
The new tests use a scripted model and cover the 14 requested cases at the pipeline level (gating, validation, verifier,
passing-tests-but-incomplete, partial, acceptance, correction, ambiguity, requirement change, multiple objectives, delayed
feedback, insufficient evidence, human override of a wrong automatic label, downgrade of an unsupported "success" or
"failure"). Real-model quality is measured by the benchmark. One new test bug was found while writing them (feedback
pointing at a later turn was not rejected) and fixed.

## Benchmark (GPT-6 Luna through `openai-codex`)

Arms: **A** manual labels (no labels exist, so nothing is classified; its "accuracy" is only the share of gold-unknown turns);
**B** one model call per completed objective, no verifier shortcut, no gate (objective boundaries taken from the gold
segmentation, which favours B); **C** hybrid: verifier + gate + one call per session. A per-turn call was not run (it would
be one call per turn: 39).

Programming tasks (shell, Python, SQL, Docker, git, tests), not formatting. Gold labels are mine, written from the evidence
shown to the evaluator; they are judgement calls, several debatable (below). One run per cell, temperature 0 but not
deterministic.

### Development set, final prompt (24 scenarios, 39 turns, `results/dev-final-ABC.json`)

| | A manual | B per objective | C hybrid |
|---|---|---|---|
| Model calls | 0 | 29 | **21** |
| Input tokens (cached / uncached) | 0 | 24,559 (0 / 24,559) | 18,681 (0 / 18,681) |
| Output tokens | 0 | 3,309 | 3,563 |
| Model time, s | 0 | 112.6 | 94.9 |
| Turn accuracy (4 classes) | n/a (0 classified) | 0.821 | 0.769 |
| False success labels | 0 | 0 | 0 |
| False failure labels | 0 | 1 | 0 |
| Gold-unknown answered unknown | n/a | 8/8 | 8/8 |
| Feedback linked to the right earlier turn and kind | 0/8 | 6/8 | 7/8 |
| Success precision / recall | n/a | 1.00 / 0.70 | 1.00 / 0.55 |
| Failure precision / recall | n/a | 0.89 / 1.00 | 1.00 / 1.00 |
| Partial precision / recall | n/a | 1.00 / 0.67 | 0.43 / 1.00 |

### Held-out set, written after development, prompt not adjusted (15 scenarios, 24 turns, `results/heldout-CB.json`)

| | B | C |
|---|---|---|
| Model calls | 18 | **14** |
| Input / output tokens | 15,208 / 2,594 | 12,402 / 2,967 |
| Turn accuracy | 0.750 | 0.792 |
| False success / false failure | 1 / 0 | 1 / 0 |
| Links correct | 5/5 | 5/5 |
| Gold-unknown answered unknown | 3/4 | 3/4 |

Both arms' single false success is the same turn (h15.1): the assistant's rewritten summary after the user's correction.
My gold called it `unknown`; the model judged the corrected attempt a success, which is arguably right, so I regard that gold
label as my mistake and did not change it.

### Earlier runs (disclosed because the evaluator and gold were adjusted between them)

| Run | Change | C acc | links | file |
|---|---|---|---|---|
| 1 | first prompt, C only | 0.821 | 4/8 | `dev-run1-prompt-v1-AC.json` |
| 2 | bare reaction turns now judged in the same call (defect: their links were lost); gold for scenario 24.0 corrected (`.gitignore` read shows content; my label was wrong) | 0.744 | 7/8 | `dev-run2-linkfix-BC.json` |
| final | prompt rule: a pure reaction turn is not an attempt (run 2 labelled "thanks" turns as success) | 0.769 | 7/8 | `dev-final-ABC.json` |

The development set was therefore used to fix two defects. The held-out set is the clean number.

### What the misses are

Almost all errors are the same kind: a **success is withheld** (`unknown` or `partial`) when the evidence is a passing test count
without the code (01, 03, 08, 10, 15, 19, h01, h07, h08), or a command with exit 1 whose meaning needs interpretation (15).
Several are defensible: 03 (the test file was edited to make tests pass) is a real warning sign. So the evaluator trades recall of
success (0.55 to 0.70) for precision (1.00 on the development set): the safe direction for a learning signal, but it means about a
third of genuine successes will not become learning evidence. Evidence compaction hides the diff and the code, which is the likely
cause; whether adding a short diff stat lifts recall was not tested. Other errors: partial vs failure at the boundary (20.0, "3 of
4 methods tested"), and C marking 3 successes as partial where the output did not prove every requirement.

## Token cost

- Manual labelling: 0 tokens, but 0 coverage; every label is human work.
- Per-objective evaluation (B): 29 calls, 27.9k tokens for 39 turns; 18 calls, 17.8k for 24 turns.
- Hybrid (C): 21 calls, 22.2k tokens (-20%) and 14 calls, 15.4k (-14%). The saving is mostly the gate and the verifier shortcut
  (3 sessions in the development set needed no call) and one call per session instead of per objective.
- Cached tokens read 0 for every call. That is what the Codex route reported through this path (uncached therefore equals input);
  it does not show that the provider had no caching. Per-call detail with latency is in each result's `ledger`.
- A call costs about 0.9k input and 0.17k output tokens per scenario. This is far smaller than a review (about 11k to 13k per the
  audit), but detection runs per session, so cost grows with sessions that carry tool evidence or a follow-up.
- Existing background infrastructure: `register_auxiliary_task("hermes_memd_learning")` and `ctx.llm.complete_structured` are
  reused (same route as the reviewer); the frozen memory review pipeline was not touched or reused.

## Limitations

- Small, hand-labelled, synthetic transcripts; one model, one run per cell; gold labels are mine and some are debatable.
- Transcripts are scripted, not captured from live Hermes sessions. The capture path (`tool_evidence` from real turn messages)
  is unit tested, and nothing was run with a live agent end to end.
- Verifier results only exist when a harness supplies them; ordinary sessions rely on the model path.
- Feedback across sessions is not linked. Outcome of partial is not learning evidence yet.
- Background-thread detection at session end, trigger policy and storage growth are not addressed.
- Does not show that learning improves after detection; the audit's phase-3 to 9 gaps remain.
