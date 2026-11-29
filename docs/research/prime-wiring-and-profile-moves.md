# Prime learning wiring (HER-15) and profile moves losing compact memory data (HER-21)

Investigated 2026-11-28 at `4101bb0a83` (upstream baseline `f42f579cf8`). Sources are this repo's
code and git history. Line numbers refer to HEAD.

Repro scripts and their temp homes are in the session scratchpad
(`repro_a.py`, `repro_b.py`). They ran against a temp `HERMES_HOME`, using the interpreter from the
existing `memd/.tmp-build/harness-final-tests` venv because system Python 3.15 has no `ruamel`.
Nothing was stubbed except `agent.memory_provider.spawn_context_thread`, which records queued
review jobs instead of starting them. No daemon was started and no model was called. To install
the plugin, `memd/clients/python/*` was copied to `$HERMES_HOME/plugins/hermes-memd`.

---

## A. HER-15: is Prime learning wired into a turn end to end?

**Answer:** mostly. Capture runs on every real turn. Registration, `status`, `list`, `label`,
`guidance`, `rollback` and `deactivate` work through the real loader. Two real bugs remain. With
both in place, a user can never start a review from the slash command, either by hand or by the
automatic trigger. The only path that works is `TaskHarness.from_plugin_context`, and it works only
when the caller passes in a real `PluginContext`.

### Trace

| Step | Where | Status |
|---|---|---|
| Config gate | `hermes_cli/config_defaults.py:1333-1343` (`learning.provider: none`, `prime.enabled/trigger/minimum_experiences/experience_threshold/scope/validation_tasks`). Validation in `hermes_cli/config.py:1239-1290`. Read at call time by `prime_integration._config()` (`memd/clients/python/prime_integration.py:23-30`) and `_active_learning_config()` (`:37-42`). | Works |
| Hidden second gate | Prime registers only from inside the memory-provider `register()` (`prime_integration.py:125-147`, `memd/clients/python/__init__.py:4-6`). That runs only when `memory.provider: hermes-memd` loads the plugin as the active provider (`plugins/memory/__init__.py:197-198`, `:374-376`; the agent calls it at `agent/agent_init.py:1386-1391`). Because the plugin source contains `register_memory_provider`, it is classed `exclusive` (`hermes_cli/plugins_manifest.py:268-275`), so general plugin discovery skips it. | With `learning.provider: prime` but any other memory provider, nothing happens and nothing warns. Undocumented. |
| Turn hook | `agent/turn_finalizer.py:779-799` fires `on_session_end` after every persisted turn, carrying `session_id, task_id, turn_id, completed, failed, interrupted, turn_exit_reason, model, provider, platform, task_instructions, final_response, api_call_count, turn_messages`. This fork commit `63218af3a9` added the payload. | Works |
| Capture | `capture_turn` (`prime_integration.py:70-122`) is registered at `:137` as a fallback hook through `_ProviderCollector.register_hook` (`plugins/memory/__init__.py:390-393` → `hermes_cli/plugins_ledger.py:191-201`). It skips validation runs and `hermes-harness:` tasks (`:75-77`), writes an idempotent experience id (`:83`) with `evaluation_status: pending_human_label`, and stores it in `get_hermes_home()/learning/prime.json` (`:33-34`, profile-aware at call time). | **Reproduced:** the real loader plus the same `invoke_hook` call wrote one experience. |
| Guidance injection | `render_guidance` is registered as a system-prompt section (`prime_integration.py:134-136`). It is rendered once per new session through `agent/system_prompt.py:118-134`, so the cached prefix stays intact. | Registered. Rendering of an accepted artifact is covered only by deterministic tests. |
| `/memd-learn` | Registered at `prime_integration.py:143-147`, forwarded to `PluginContext.register_command` (`hermes_cli/plugins.py:678`). | **Reproduced:** `get_plugin_commands()` contains `memd-learn`. `status`, `list` and `label` answer. |
| Automatic review | `_queue_automatic_review` (`prime_integration.py:249-289`) claims a one-shot trigger and starts `_review` through `spawn_context_thread`. | **Bug 1** (below) |
| Review | `_review` (`:167-246`) calls `ctx.llm.complete_structured` (`:157-164`, aux task `hermes_memd_learning`) and evaluates baseline and candidate through `ctx.subagent_lifecycle` (`:198-242`). | **Bug 2** (below) |
| Memory writes | Prime writes **only** `prime.json` (`prime_learning.py` `_write` `:104`; it imports nothing from memd). Nothing is written to the Rust memory store or to Hermes MEMORY.md. "Review jobs → memory writes" is not a Prime path. Memory writes come from native background review (`memd/NATIVE_REVIEW.md`), which is separate. | By design |
| `TaskHarness` | `memd/clients/python/task_harness.py`. Nothing in `agent/`, `hermes_cli/`, `gateway/` or `tui_gateway/` calls it. It is a library API (`from_plugin_context` `:27-42`, `run_hermes` `:134-197`) that a script drives. | Not wired into turns, by design |

### Bug 1: `/memd-learn label` never queues an automatic review

`memd/clients/python/prime_integration.py:347-349` (added in `63218af3a9`):

```python
if outcome is not None and _queue_automatic_review(
    ctx, learner, config.get("prime", {}), parts[1]
):
```

`config` is already the `learning.prime` sub-mapping, because `_active_learning_config()` returns
`config.get("prime")` (`:41-42`). So `config.get("prime", {})` is always `{}`, the trigger falls
back to `"manual"` (`:251`), and the function returns `False` (`:252-253`).
`TaskHarness.from_plugin_context` does pass the right mapping (`task_harness.py:39-42`), which is why
its path works.

Repro output (`trigger: after_objective`): `Recorded success outcome for 9034…` /
`automatic reviews queued: 0`.

**Smallest fix:** pass `config` instead of `config.get("prime", {})`. That is a one-token change.
Invariant test: build `_learn_command` with `_config = {"provider": "prime", "prime": {"trigger":
"after_objective", ...}}`, label an experience in scope, and assert that one review was queued.
Every existing test either passes `object()` as `ctx` with no trigger configured
(`memd/tests/test_prime_learning.py:297-300`) or calls `_queue_automatic_review` directly
(`:387-443`), so none of them catches this.

### Bug 2: `/memd-learn review` always fails under the real loader

`register(ctx)` closes over `ctx` (`prime_integration.py:144`). Under the real loader, `ctx` is
`plugins.memory._ProviderCollector`. Its `__getattr__` forwards only `register_*` names and raises
`AttributeError` for everything else (`plugins/memory/__init__.py:419-424`, upstream `c600fd46bd`).
`_review` needs `ctx.llm` and `ctx.subagent_lifecycle`, which are real `PluginContext` members
(`hermes_cli/plugins.py:382-397`). So the review fails at `_llm_json` (`prime_integration.py:158`).

Repro output: `/memd-learn review -> Prime learning action failed: AttributeError: llm`. The
traceback ends at `plugins/memory/__init__.py:424`.

If Bug 1 were fixed alone, the automatic review it queues would fail in the same way. It would be
logged as `Automatic Prime review failed` and the trigger would be marked `failed`
(`prime_integration.py:283-285`).

The tests miss this because the review test injects `SimpleNamespace(llm=…, subagent_lifecycle=…)`
(`memd/tests/test_prime_learning.py:359`) and the registration test uses a fake `Context`
(`:260-278`). The live run in `docs/TEST_REPORT.md:21-28` used `TaskHarness`, and its review ran on
a real context.

**Smallest fix:** make the change in the generic collector, not in the plugin. This follows the
"widen the generic plugin surface" rule in `plugins/AGENTS.md`. The collector's own docstring
promises "the full plugin surface" (`plugins/memory/__init__.py:362-364`). In `__getattr__`, forward
public non-`register_*` attributes that `PluginContext` defines:

```python
if not attr.startswith("register_"):
    from hermes_cli.plugins import PluginContext
    if attr.startswith("_") or not hasattr(PluginContext, attr):
        raise AttributeError(attr)          # typos still fail loudly
    return getattr(self._plugin_context(), attr)
```

The invariant test should load a frozen provider through `load_memory_provider` that calls
`ctx.llm` from a registered command handler, then assert that it gets a `PluginLlm` and no
`AttributeError`.

### Minor observations (not bugs in the turn path)

- `on_session_end` also fires at real session end or interrupt with a smaller payload
  (`hermes_cli/cli_shutdown.py:184-190`, `tui_gateway/session_lifecycle.py:389`). `capture_turn`
  then records one extra `interrupted` experience per session with empty instructions
  (`task_id = session_id`, `prime_integration.py:80-83`).
- `trigger: disabled` only blocks automatic review. Capture still runs. The real off switch is
  `enabled: false` or `provider: none`.
- Not verified: `/memd-learn` registers only when an `AIAgent` is built (`agent_init.py:1391`).
  If a surface builds its agent lazily, the command may not exist before the first message.

### Statements now wrong in `docs/HARNESS_COMPLETION_AUDIT.md`

| Line | Current statement | Correct statement |
|---|---|---|
| 3-4 | Audit of `5a4880a14d` on `codex/b2-memory-subagent` | Code is now at `4101bb0a83` on `main`. Prime runtime wiring landed in `63218af3a9`. |
| 29 | "Nine tests … pass. The harness is not yet attached to normal Hermes session configuration or automatically invoked after completed Hermes turns." | `memd/tests/test_prime_learning.py` has 23 tests. Experience capture *is* attached: `capture_turn` runs on `on_session_end` after every persisted turn (`agent/turn_finalizer.py:783-799`). It is gated by `learning.provider: prime` **and** `memory.provider: hermes-memd`. `TaskHarness` itself is still invoked only by scripts. |
| 30 | "Candidate generation is an injected callable … A real reviewer call, isolated execution … validation-set configuration, and actual Hermes outcome capture remain to be integrated." | The reviewer is `ctx.llm.complete_structured` (aux task `hermes_memd_learning`). Paired baseline and candidate runs go through `ctx.subagent_lifecycle`. Validation tasks are `learning.prime.validation_tasks`. Outcomes come from explicit `/memd-learn label`. Both review entry points from `/memd-learn` are broken (Bugs 1 and 2). Only a `TaskHarness` built with a real `PluginContext` reaches review. |
| 31 | "There is not yet a Hermes-owned configuration path or future-provider registration seam" | `learning` is in `DEFAULT_CONFIG` (`config_defaults.py:1333`) and validated (`config.py:1239-1290`). `create_learning_provider("none"\|"prime")` and the `LearningProvider` protocol are the seam. AVO is still absent. |
| 32 | "not yet wired into Hermes' task/session lifecycle" | Still true for `TaskHarness`. Per-turn capture uses `capture_turn` instead. Say both. |
| 34 | "Prime/runtime usage docs and a current consolidated functional test report remain" | `docs/PRIME_LEARNING.md`, `docs/HARNESS_CONFIGURATION.md` and `docs/TEST_REPORT.md` exist. |
| 44-46 | "The canonical Hermes suite could not start …" | Superseded by `docs/REMAINING_BLOCKERS.md:31-36` (canonical 234/0/3). |

### Statements now wrong in `docs/REMAINING_BLOCKERS.md`

| Line | Current statement | Correct statement |
|---|---|---|
| 3-5, 40-43 | "The only remaining live evidence gap is actual Prime candidate evaluation …"; "All … deterministic learning validation blockers … have been resolved." | Two wiring bugs remain. `/memd-learn label` never queues automatic review (Bug 1). `/memd-learn review`, and any automatic review queued from the label path, fails with `AttributeError: llm` under the real loader (Bug 2). |
| 37-38 | "Runtime registration was verified." | Registration is verified, but the registered handler's `review` action cannot run. |
| 98-100 | "Prime integration now has … trigger modes. It queues only for explicitly labeled known outcomes" | Trigger modes work only on the `TaskHarness.on_objective` path. The interactive label path ignores them. |
| 106-108 | "The profile-local store, capture hook, next-session guidance, activation, and rollback have deterministic functional tests." | True, but the tests bypass the real `_ProviderCollector` context (`test_prime_learning.py:260-278, 300, 359`). That is how both bugs were missed. Add one test that goes through `load_memory_provider`. |

---

## B. HER-21: do profile moves drop compact memory data?

**Answer:** yes. Every path that copies sessions between databases drops
`initial_context_snapshots`, `initial_context_snapshot_diagnostics` and
`compaction_memory_extractions`. Each path copies a hand-written table list, and the fork-added
tables (`a5d827f889`, `hermes_state_common.py:443-472`) were never added to any of them.

### Schema facts (from `PRAGMA foreign_key_list` on a fresh `SessionDB`)

```
initial_context_snapshots.session_id            -> sessions.id                         ON DELETE CASCADE
initial_context_snapshot_diagnostics.session_id -> initial_context_snapshots.session_id ON DELETE CASCADE
compaction_memory_extractions.session_id        -> sessions.id                         NO ACTION
messages.session_id                             -> sessions.id                         NO ACTION
session_model_usage.session_id                  -> sessions.id                         CASCADE
(lazy) telegram_dm_topic_bindings.session_id    -> sessions.id                         CASCADE  (hermes_state_telegram.py:57)
```

`compression_locks` has a `session_id` column but no foreign key. The writer runs with
`PRAGMA foreign_keys=ON` (`hermes_state.py:797`).

### Every path that copies sessions between stores or recovers them

| Path | Code | What it copies | Result (reproduced) |
|---|---|---|---|
| `hermes sessions repair-profiles` move | `hermes_cli/sessions_repair_profiles.py:391-429` → `hermes_state_profile_repair.py:180-200` (export), `:202-234` (import), `:243-256` (delete) | sessions, system prompt / tool pin, messages, `session_model_usage` | Target gets 0 snapshot, diagnostics and extraction rows. Then `delete_moved_session` **raises `IntegrityError: FOREIGN KEY constraint failed`** because of the extraction row (NO ACTION). The error is stored in `_errors` (`sessions_repair_profiles.py:426-427`), so the session stays duplicated in both stores, and every rerun fails the same way. |
| Same move after the planned `ON DELETE CASCADE` on `compaction_memory_extractions` | (repro 1b) | same | The delete succeeds and cascades. **Snapshot, diagnostics and extraction receipt are now gone from both stores, with no error.** The planned cascade turns a loud failure into silent data loss unless the move is fixed first. |
| `hermes sessions export` / `import` | `hermes_state_portability.py:288-339` (export, messages only), `:610-654` (import) | session row and messages | Target gets 0 compact rows. |
| `hermes sessions recover` | `hermes_cli/session_recovery.py:26-29` (`_CANONICAL_TABLES`), `:1222-1231` (copy loop), `:745` (`_DEPENDENT_TABLES`) | hand-listed tables plus the lazy auxiliary registry (`:42-45`) | Output has 0 compact rows, **and the report says `complete: True, verified: True`**, because verification only counts the listed tables (`:1238-1246`). |
| Foreign import (`hermes_cli/foreign_sessions.py:231`, `foreign_sessions_browser.py:90`) | creates new sessions from other tools | — | Not affected. There are no source snapshots. |
| `transfer_active_session` (`hermes_cli/active_sessions.py:596`) | moves a lease entry in a JSON registry | — | Not a database copy. |
| Lineage rotation (`agent/conversation_compression.py:3408-3414`) | new child session in the same store | — | Not a copy. The child gets its own snapshot by design. |

**Effects.** On a resumed session, `agent/conversation_loop.py:753` sets
`_initial_context_allow_create = False`. Whenever the stored prompt cannot be reused (`:771`) and
compact context is enabled, `agent/compact_initial_context.py:27-28` then raises "this existing
session lineage has no persisted compact initial context". Losing the extraction receipt
(`compaction_id = "compression:<parent>"`, `agent/compaction_memory_extraction.py:71-79`) removes the
idempotency claim. A repeat extraction for that lineage would write the same memories into memd a
second time.

Related (separate decision): in-store `delete_session` and the prune paths
(`hermes_state_sessions.py:199-202`, `:1751-1752`, `:1827-1828`, `:1865-1866`;
`hermes_state_maintenance.py:112`, `:324-325`) hit the same NO ACTION foreign key. The planned
`ON DELETE CASCADE` fixes those, and that is correct for deletion.

### Simplest generic fix: derive session-owned rows from the schema's foreign keys

One small helper, for example in a new sibling `hermes_state_session_graph.py`. Every path uses it
instead of its own list:

1. **Find the dependents.** `session_dependents(conn)` walks `PRAGMA foreign_key_list` over
   `sqlite_master` tables. It starts from `sessions.id` and follows edges transitively, so
   diagnostics is found through snapshots. It skips the self-reference
   `sessions.parent_session_id` and the parent-direction `system_prompts` edge, which the move
   already re-stores. It returns `(table, fk_col, parent_table, parent_col)` in parents-first order.
2. **Export.** For each edge, run
   `SELECT * FROM child WHERE fk_col IN (SELECT parent_col FROM parent WHERE <parent predicate>)`
   and collect the rows into `payload["dependents"][table]`. The existing `messages` and `usage`
   keys become two entries of this map.
3. **Import.** Insert in the same order with `INSERT OR IGNORE`.
   - Drop columns the target table lacks, as `_insert_row` already does
     (`hermes_state_profile_repair.py:236-241`).
   - Skip a table the target lacks, such as a lazy telegram table, and report it.
   - Drop the rowid alias (`INTEGER PRIMARY KEY`) so `messages.id` is reassigned. That makes the
     only remaining special rule the existing `messages.display_order` skip (`:58`).
   - `OR IGNORE` keeps the "write-once, never replaced" snapshot rule even if the target already
     has a row.
4. **Verify before delete.** Compare per-table row counts between payload and target for every
   dependent table. Today only messages are compared (`sessions_repair_profiles.py:410`). Then
   delete as today; once all dependents cascade, the sessions-row delete removes them.
5. **Recovery.** Copy every table that both the source and the fresh destination schema define,
   instead of `_CANONICAL_TABLES`. Exclude FTS shadow tables, which `_finalize_derived_metadata`
   rebuilds. Derive `_DEPENDENT_TABLES` (`session_recovery.py:745`) from the same helper.
   Verification then counts what was actually copied.
6. **Portability export/import.** Use the same `dependents` map, restricted on import to tables
   that reference `sessions` in the *target* schema, because import reads user-supplied JSON. Use
   `INSERT OR IGNORE` here too.

**Why it is sound:**
- The foreign keys already encode ownership. They are what makes the cascade and the
  `IntegrityError` happen, so a new session-owned table is covered by declaring its foreign key and
  no list has to be updated.
- Runtime coordination state has a `session_id` but no foreign key (`compression_locks`, leases,
  delegations), so it is correctly left out.
- `PRAGMA` reports each database's real schema, so older stores work too.

**Caveats:**
- One behaviour changes: `telegram_dm_topic_bindings` rows would now move with their session
  instead of being cascade-deleted from the source (`hermes_state_profile_repair.py:245-246`). I
  think moving is better (the DM topic keeps its binding), and `OR IGNORE` keeps an existing target
  binding. This is a decision for the owner.
- A future session-owned table that omits its foreign key would be skipped silently. The schema
  convention ("session-owned ⇔ FK to sessions") should be written down beside `SCHEMA_SQL`.

**Ordering with the cascade decision:** land the generic move/recovery copy **before or together
with** `ON DELETE CASCADE` on `compaction_memory_extractions`. Repro 1b shows the cascade alone
converts today's failed move into silent loss.

**Suggested invariant test:** seed a session with one row in every table returned by
`session_dependents()`, move it A→B, and assert per-table counts are equal and the source is empty.
Because the test iterates the derived set, it is not a change-detector.
