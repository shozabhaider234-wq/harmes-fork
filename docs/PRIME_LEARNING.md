# Prime-inspired learning

Prime-inspired procedural learning is opt-in and profile-local. This implementation
provides the `none` and `prime` learning-provider modes; NVIDIA AVO is not implemented.
The detailed API and store behavior are documented in
[`memd/PRIME_LEARNING.md`](../memd/PRIME_LEARNING.md).

## Runtime behavior

With `learning.provider: prime`, Hermes captures durable foreground turns once with
their task text, final response, execution status, trajectory/tool references, model
routing facts, and the guidance version frozen into that session. Outcomes remain
unknown until explicitly evaluated or labeled. A completed ordinary conversation is
not assumed to be successful.

The candidate generator uses the configured auxiliary model route. Candidate validation
executes the same fixed tasks through Hermes leaf subagents twice: baseline guidance,
then candidate guidance. Objective checks (`contains`, `not_contains`, `equals`) stay
local; they are not sent to the reviewer or task agent. Evidence records the actual
execution provider/model, run state, check outcomes, and response hashes. Activation
requires no regressions and strict objective improvement. Rejected and failed candidates
stay inactive. Accepted artifacts persist by version; later sessions receive their
frozen guidance, and rollback/deactivation preserves the history.

Automatic triggers are opt-in: `disabled`, `manual`, `after_objective`, and
`after_n_experiences`. Only explicit known outcomes qualify. Threshold triggers are
batched, durable trigger claims prevent duplicate jobs, and validation runs are excluded
from experience capture. Candidate generation never activates unvalidated guidance.

## Configuration and commands

`learning.provider: prime` requires `memory.provider: hermes-memd`. Prime ships inside that
memory plugin and registers only when it is the active memory provider. With any other
memory provider, nothing is captured, `/memd-learn` is not registered, and no warning is shown.

```yaml
memory:
  provider: hermes-memd
learning:
  provider: prime
  prime:
    enabled: true
    trigger: manual
    minimum_experiences: 3
    experience_threshold: 5
    scope: global
    validation_tasks: [] # configure fixed tasks with local objective checks before review
```

`none` is the default provider. When Prime is enabled, `manual` is the default trigger.
Use `after_objective` to queue after a known objective result, or
`after_n_experiences` with `experience_threshold` for batches.

```text
/memd-learn status
/memd-learn list
/memd-learn label <experience-id> success|failure|unknown
/memd-learn review
/memd-learn decisions
/memd-learn guidance
/memd-learn rollback <version|off>
/memd-learn deactivate
```

## Verification status

The E: isolated profile is authenticated with Hermes-owned Codex OAuth and configured for
`openai-codex` / `gpt-6-luna`. Real Hermes task-harness runs persisted objectively evaluated
experiences. Prime called its configured auxiliary reviewer, which resolved to
`openai-codex` / `gpt-6-luna`; it legitimately returned no refinement for the available
experiences. No live candidate was produced, so no real-model baseline/candidate comparison
or live activation is claimed.

Deterministic Prime/task-harness tests cover capture, persistence, deduplication, automatic
trigger claims, candidate validation, activation, rejection, rollback, and error recording.
They establish successful activation and rollback on controlled fixtures, not model
improvement. The updated memd Python suite passed 46 tests with 2 Windows Unix-socket skips;
the 23 Prime tests are included in that count. The native background memory reviewer also
ran with a real model and persisted a synthetic fact retrievable in a fresh Hermes session.

The Prime slash command is `/memd-learn`; Hermes reserves `/learn` for its built-in skill
learning command. `_review` uses the configured auxiliary route and requests Hermes leaf
subagent executions for paired validation whenever the reviewer proposes a candidate.
### Complete review with a fake model (HER-27)

`tests/plugins/memory/test_prime_review_e2e.py` runs complete reviews. Real code: the memory
provider loader loading a copy of `hermes-memd` installed in a temporary `HERMES_HOME`, a parent
`AIAgent` whose turns are captured as experiences, the CLI plugin slash-command dispatch, the
auxiliary LLM route and the subagent lifecycle. The only fake is the model: a loopback
OpenAI-compatible server with scripted answers. No memd daemon runs (the endpoint is a closed
loopback port), and the test blocks non-loopback socket connections made by the test process.

- Manual `/memd-learn review` recorded an **accepted** candidate (version 1) in
  `learning/prime.json`.
- A review queued by `/memd-learn label` (`after_objective`) recorded a **rejected** candidate
  (no strict improvement over the active version), and version 1 stayed active.
- Validation children added no experiences.

Bugs found by or around this run, now fixed:

- Validation children rendered the active guidance in their system prompt, so both variants
  included it and a candidate could pass only because the version it would replace was still
  present. Validation runs now render no stored guidance.
- A validation run that failed, was interrupted or timed out scored 0, so a failed baseline
  could activate a candidate. The review now fails without a decision and cancels a run that
  timed out.
- Experiences cited by a `failed` proposal could never be reviewed again. They are eligible
  for a later manual review. The failed automatic-trigger claim stays claimed.

Only the CLI dispatch was run end to end. The gateway and TUI/desktop parent binding is covered
by `tests/test_plugin_command_subagent_parent.py` with a stand-in handler. **No live model run**
has exercised any of this, so it says nothing about real candidate quality or provider behaviour.
Profile switching under multiplexing is also unverified. With `after_objective` and the default
`minimum_experiences: 3`, labels before the third queue a review that records a `failed` trigger.

Because the live reviewer produced no candidate, post-restart live guidance activation and
live rollback remain unverified. See [TEST_REPORT.md](TEST_REPORT.md) for receipts and the
remaining validation limit.

No memory or general benchmarks, efficiency optimization, or AVO learning was performed.
