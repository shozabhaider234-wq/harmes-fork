# Compaction memory extraction: in-place runs, scan cap, failures (HER-11, HER-12)

Research for Linear HER-11 and HER-12, plus design constraints for the fix tickets HER-16
(duplicate check), HER-17 (generated user-role rows) and HER-20 (extraction records cascade).
Checked against HEAD `4101bb0a83`. Line numbers refer to that tree. Terms follow `GLOSSARY.md`
("extraction record", not "receipt").

## Background (what the code does today)

- Extraction is called only in the rotation branch of `_commit_compaction`
  (`agent/conversation_compression.py:3816-3822`), gated on
  `memory.compact_initial_context.enabled` and `extract_on_compaction`
  (`agent/agent_init.py:1315-1318`). The default is `compression.in_place: True`
  (`hermes_cli/config_defaults.py:683-688`), so with default settings extraction never runs.
- Native end-of-session memory extraction already runs in **both** modes, at the top of the same
  commit: `agent.commit_memory_session(messages)` with the comment "Memory extraction runs in BOTH
  modes: pre-compaction turns are summarized away whether or not the id rotates"
  (`agent/conversation_compression.py:3732-3734`; `run_agent.py:871-876`).
- The extraction record key is `compression:{parent_session_id}`
  (`agent/compaction_memory_extraction.py:70-71`), claimed with `INSERT OR IGNORE`
  (`hermes_state_sessions.py:762-773`). In place, the session id never changes, so the second and
  later compactions of a session hit the first record and return `reused`
  (`agent/compaction_memory_extraction.py:77-83`; contract shown in
  `tests/hermes_state/test_compression_lineage_guard.py:96-97`).
- The table is `compaction_memory_extractions(compaction_id TEXT PRIMARY KEY, session_id, status,
  result_json, updated_at)` (`hermes_state_common.py:457-463`).
- The compact memory snapshot is rebuilt only when rotation publishes a child
  (`agent/conversation_compression.py:3408-3414`). An in-place compaction keeps the snapshot bytes
  (`website/docs/user-guide/features/memory.md:33`; GLOSSARY "frozen when created").
- The scan cap is `_MAX_INPUT_CHARS = 12000` counted from the oldest user message, and
  `_MAX_CANDIDATES = 8` (`agent/compaction_memory_extraction.py:14-15, 31-56`).
- Ingest goes through `HermesMemdProvider.ingest_memory`, which loads the native memory config,
  raises `ValueError` when the target store is disabled, and writes through `RustMemoryStore`
  created with `memory_char_limit` / `user_char_limit` (`memd/clients/python/hermes_bridge.py:337-361`).
  `RustMemoryStore.remember` raises `RuntimeError` on any failed `add`
  (`memd/clients/python/native_store.py:84-95`). `MemoryStore.add` refuses an entry that would pass
  the char limit and returns success without writing for an exact existing entry
  (`tools/memory_tool_store.py:277-297`). `_mutate` folds transport errors into a failure dict
  (`memd/clients/python/native_store.py:118-119`).
- A failed ingest re-raises (`agent/compaction_memory_extraction.py:127-132`), which ends the whole
  run as `incomplete`, and an incomplete record is never re-run.

### Repro (scratchpad, temp `HERMES_HOME`, no daemon)

Run with the project's harness venv under `memd/.tmp-build/.../venv` and `python -I`, with the repo
on `sys.path`:

- `_candidates([{"role":"user","content":"x"*12500}, {"role":"user","content":"Decision: newest statement uses SQLite."}])`
  returns `([], 0)`. The newest labelled statement is lost (HER-12, issue 7 confirmed).
- `user_originated_turn_view` returned `None` for a row with `_compressed_summary`, a content-only
  summary, `COMPRESSION_CONTINUATION_USER_CONTENT`, `display_kind="internal_notification"`,
  `display_kind="hidden"`, the todo snapshot row, and the real length-continuation stubs. It
  returned the typed text for a plain row, a `/steer` row (`display_kind="steer"`), and the live
  part after the end marker of a summary carrier.
- `extract_user_instruction_from_skill_message` returns a gateway auto-load skill row **unchanged**,
  so the skill body would be scanned.

## Why "no retry" was documented as intentional

- The code comment says the incomplete record "keeps retries from blindly duplicating writes"
  (`agent/compaction_memory_extraction.py:130-131`). The docstring: "favors precision over recall.
  Failed extraction is recorded and compression proceeds" (`:63-64`).
- The E2E report: "The incomplete receipt is intentionally stable for idempotency, so a later retry
  of that same compaction does not silently re-extract; recovery requires a separately defined
  retry/new compaction policy" (`benchmarks/compact_initial_context/E2E_VERIFICATION.md:113`,
  untracked file). The E2E test pins it (`tests/agent/test_compact_initial_context_rust_e2e.py:386-391`).
- The memd design avoids automatic retry in the engine: "Conditional commits return an explicit
  conflict rather than adding a new automatic extraction retry policy in the Rust engine"
  (`memd/NATIVE_REVIEW.md:128-129`).
- The user guide repeats it (`website/docs/user-guide/features/memory.md:35`). It was added in
  `a5d827f889` with no other rationale in the commit.

So the reason is **idempotency** (no duplicate writes), and a retry policy was deferred, not
rejected. That reason no longer needs the record: the store already skips an exact existing entry
(`tools/memory_tool_store.py:286-287`), and the candidate text is deterministic
(`f"{category.title()}: {body}"`, `agent/compaction_memory_extraction.py:102`). With HER-16's
exact-match check, a re-run cannot write twice. Also binding: HER-7 decided "memory problems never
stop a turn or compression" (Linear HER-5, Decisions so far).

---

## Decision A (HER-11): extraction under in-place compaction

### Options

1. Rotation-only, documented. No code change. Leaves the feature off under the default config.
2. Run in both modes, key `compression:{session_id}:{uuid}`. Unique, but a retry of the same
   compaction gets a new key, so there is no stable identity.
3. Run in both modes, key from a counter column or a new table. Needs a schema change, which
   conflicts with HER-20 (rebuild only to add the delete rule, `SCHEMA_VERSION` unchanged).
4. **Run in both modes, key `compression:{session_id}:{watermark}`**, where `watermark` is
   `SessionDB.get_active_message_watermark(session_id)` (`hermes_state_messages.py:897-903`,
   MAX(id) of active rows). Derived from data that already exists. No schema change.
5. Run in both modes, no record and no claim, relying only on exact dedupe. This loses the
   per-compaction outcome that tests and benchmarks read
   (`tests/agent/test_compact_initial_context_rust_e2e.py:270-288`,
   `benchmarks/compact_initial_context/prepare_lineage_question.py:134`), and drops the guard
   against concurrent compressors.

### Evidence for option 4

- Message ids are `INTEGER PRIMARY KEY AUTOINCREMENT` (`hermes_state_common.py:474-475`), so ids are
  never reused. `archive_and_compact` soft-archives the covered rows and inserts the compacted set
  as "fresh active rows" (`hermes_state_messages.py:1080-1083`). After a committed in-place
  compaction, the next one sees a strictly larger watermark, which gives a new key. A failed
  in-place commit is atomic (`agent/conversation_compression.py:3845-3848`), so a retry with no new
  rows gets the same key. This is the identity we want.
- Rotation: one parent publishes one child. The same formula gives one key per parent, and a
  rollback retry with no new rows reuses it (the case in
  `tests/agent/test_compact_initial_context_rust_e2e.py:252-288`).
- The durable compression lock serializes compactions of a session and captures the same MAX(id)
  watermark at lease start (`agent/conversation_compression.py:2635-2638, 2748-2758`). Reading it
  again inside the extractor needs no new parameter. Rows appended during the summary only make
  the key larger, which is harmless.
- Prompt caching: extraction writes only to memd. In place, the system prompt and snapshot are
  unchanged (`agent/conversation_compression.py:3799` re-stores the same prompt;
  `agent/compact_initial_context.py:16-27` returns the existing snapshot for the session id). Rows
  learned in place reach `memd_memory.recall` at once, and the next new session or child snapshot.
- HER-20 compatibility: the table and columns are unchanged and `session_id` is still the session
  whose rows were compacted, so `ON DELETE CASCADE` on `session_id` removes a session's records in
  both modes. Old `compression:{sid}` rows remain valid historical records. Nothing is migrated or
  deleted.

### Chosen approach

Option 4. Call the extractor once, right after `agent.commit_memory_session(messages)`
(`agent/conversation_compression.py:3734`), for both modes, and delete the rotation-only call
(`:3817-3822`). The gate stays as it is.

Why it is simplest and generic: one call site instead of a per-mode one, at the seam the code
already uses for "memory extraction before turns are summarized away". The identity is derived from
the data, with no new column, counter, config key or constant. One rule covers both modes.

### Exact behaviour rules

1. Extraction runs on every `_commit_compaction` when `compact_initial_context.enabled` and
   `extract_on_compaction` are true, whatever `compression.in_place` is. It runs before the
   anti-growth guard, the in-place archive and child publication. In rotation, the E2E ordering
   still holds: `commit_memory_session` < Rust write < child publication
   (`tests/agent/test_compact_initial_context_rust_e2e.py:295-296`).
2. `compaction_id = f"compression:{session_id}:{db.get_active_message_watermark(session_id)}"`,
   computed inside `extract_before_child_context`. Its signature is unchanged. The function's
   result includes `compaction_id` so callers and tests can look the record up.
3. Claim: insert a `running` record, or take over an existing record whose status is
   `incomplete`. A `complete` record is reused (`reused: True`, no writes). A `running` record is
   not taken over, because the compression lock means it belongs to a live or crashed run. A
   crashed `running` record is replaced in practice by the next compaction, which has a new key.
4. An in-place compaction never rebuilds the current session's compact memory snapshot.
5. Extraction failures never raise into compaction (HER-7).
6. Out of scope, recorded for later: micro-compaction archives rows through its own
   `archive_and_compact` call (`agent/micro_compaction.py:429`) without `commit_memory_session`.
   It stays out, matching native extraction.

### Files to change

- `agent/conversation_compression.py`: move the call. Net zero lines, no facade growth.
- `agent/compaction_memory_extraction.py`: key derivation; return `compaction_id`.
- `hermes_state_sessions.py:762-773`: `begin_compaction_memory_extraction` becomes
  `INSERT ... ON CONFLICT(compaction_id) DO UPDATE SET status='running', updated_at=excluded.updated_at
  WHERE compaction_memory_extractions.status='incomplete'`. `rowcount == 1` means claimed.
  Update the docstring.
- `website/docs/user-guide/features/memory.md:33-35`: see the wording below.
- Tests and helpers that use the literal `compression:{sid}`:
  `tests/agent/test_compact_initial_context_rust_e2e.py:270,287,312,364`,
  `tests/hermes_state/test_compression_lineage_guard.py:96-99`, and (untracked)
  `benchmarks/compact_initial_context/prepare_lineage_question.py:134` and
  `E2E_VERIFICATION.md:113`.

### Invariant tests

- A-1 (`tests/agent/`, real `SessionDB` in temp `HERMES_HOME`, fake memd provider, `in_place=True`):
  run two in-place compactions of one session. A labelled statement typed before compaction 1 and
  a different one typed between 1 and 2 are both stored, the session id never changes, and the two
  extraction records have different ids. Red on base, which stores nothing in place.
- A-2 (`tests/hermes_state/`): for one `compaction_id`, `begin_` → `finish_(incomplete)` → `begin_`
  claims again, while `finish_(complete)` → `begin_` does not. Also extend the real-Rust E2E
  (`test_compact_initial_context_rust_e2e.py:386-391`): after the daemon comes back, the retry
  stores the candidate exactly once. This intentionally inverts today's `reused` assertion.

### Guide wording (settles issue 13), replacing `memory.md:35` and the in-place sentence at `:33`

> At every compression commit, in place (the default) or with a child lineage, Hermes first
> finishes its conversation summary. Then it runs a deterministic extraction over explicitly
> labelled lines in text you typed (`Decision:`, `Preference:`, `Constraint:`, `Goal:`,
> `Correction:`, `Project progress:`, `Lesson:`). This includes `/steer` messages and the
> instruction after a skill command. Compaction summaries, skill bodies, assistant and tool
> messages, and internal notices are ignored. Newest statements are considered first.
> Credential-like and unsafe candidates are rejected, and exact duplicates of stored memories are
> skipped. Conflicting claims are kept with provenance.
>
> Learned memories are stored through the native memory limits
> (`memory.memory_char_limit` / `memory.user_char_limit`). A candidate that does not fit, or whose
> store is disabled, is skipped and counted in the extraction record. They are available at once
> through `memd_memory.recall` and in the compact snapshot of the next new session or child
> lineage. An in-place compaction keeps the current session's snapshot bytes unchanged.
>
> Each compaction has its own extraction record. If the same compaction is retried, a complete
> record is reused and an incomplete one is run again, and exact duplicates are never written
> twice. If a committed compaction's extraction could not finish, for example because the memory
> daemon was down, its statements are not learned later. They remain in the compaction summary and
> in the searchable session history. Extraction never blocks compression. Set
> `extract_on_compaction: false` to turn it off.

---

## Decision B (HER-12): scan cap, native limits, failures, retry

### Options

- Scan: (a) keep 12,000 chars and scan newest first; (b) derive a cap from the compressor's
  threshold or context window; (c) **no cap, newest first**.
- Size limits: (d) ingest straight into memd, bypassing native limits; (e) **keep native limits,
  skip candidates that do not fit and count them**.
- Failures and retry: (f) in-call retry with backoff while the daemon is down; (g) backfill later
  from archived rows; (h) the status quo (first error ends the run, never re-run);
  (i) **per-candidate isolation, plus re-running an incomplete record when the same compaction
  runs again**.

### Evidence

- The scan input is the in-memory `messages` list the compressor was handed. Compaction exists
  because that list reached the configured threshold, so the context window and threshold already
  bound it. The scan is regex over user lines only; the threat scan runs only on matched lines
  (`agent/compaction_memory_extraction.py:36-50`). A second fixed cap bounds nothing the context
  window does not already bound, and it is the "static, non-adaptive" number the principles rule
  out. The same holds for `_MAX_CANDIDATES = 8`. The adaptive bound on writes is the profile's
  configured native capacity, which the store enforces (`tools/memory_tool_store.py:288-293`).
- Bypassing native limits (d) breaks the native tool. A store over its limit blocks every later
  addition until it is consolidated (`tools/memory_tool_store.py:158-164`), and the same Rust
  inventory backs `RustMemoryStore` (`memd/clients/python/native_store.py:35-40, 97-117`). It would
  also create a second, unbounded class of records. Rejected.
- In-call retry (f) needs new attempt and backoff numbers on the blocking compaction path, and the
  project chose not to add an automatic retry in the engine (`memd/NATIVE_REVIEW.md:128-129`).
  Rejected.
- Backfill (g) needs reading archived rows by id range, a cursor, and cross-lineage handling for
  rotation. Too many parts for the gain; recorded as a possible later option.
- Exact dedupe at two layers (HER-16 in the extractor, `add` in the store) makes a re-run
  idempotent, so (i) needs no failure classification: re-running repeats only what did not land.

### Chosen approach

(c) + (e) + (i).

Why it is simplest and generic: it removes two constants and the re-raise. The only bound is the
user's existing memory config. There is no error taxonomy, since every per-candidate exception is
handled the same way. Retry is one SQL clause (Decision A, rule 3).

### Exact behaviour rules

1. Scan every row of `messages`, newest row first and newest line first within a row. Text comes
   from the HER-17 gate below. No character cap and no candidate-count cap. The within-run `seen`
   set keeps the newest occurrence.
2. Read the inventory once (`provider.memory_inventory()`). If the provider is missing or the
   inventory read fails, finish as `incomplete` with the error and nothing stored. This is the
   daemon-unavailable case.
3. For each candidate not already present (HER-16 exact match), call `ingest_memory`. Catch any
   exception from that candidate, append `{"category", "error": str(exc)[:300]}` to `skipped`
   (the existing truncation, `agent/compaction_memory_extraction.py:151`), and continue. This
   covers full memory, a disabled target, a CAS conflict and a mid-run outage.
4. Status is `complete` only if the inventory read succeeded and no candidate was skipped.
   Otherwise it is `incomplete`. The record keeps the `stored`, `duplicates`, `skipped` (list and
   count), `rejected`, `candidate_count` and `input_characters` (all live user text scanned) fields.
5. An `incomplete` record is re-run when the same `compaction_id` is extracted again (Decision A,
   rule 3). Nothing else schedules a retry.
6. Nothing raises into compaction. Record-write failures stay logged as today
   (`agent/compaction_memory_extraction.py:142-146, 154-157`).

### Files to change

- `agent/compaction_memory_extraction.py` only, plus the guide text above. Remove
  `_MAX_INPUT_CHARS` and `_MAX_CANDIDATES`, reverse the scan, and replace the `raise`
  (`:127-132`) with per-candidate handling. The module stays well under 200 lines.

### Invariant tests

- B-1: the newest labelled statement is extracted however much older user text precedes it.
  Use filler many times larger than any plausible cap, and do not reference a constant.
  Red on base (repro above).
- B-2: with a provider whose `ingest_memory` raises for one candidate, the other candidates are
  stored, `skipped` names exactly the failed one, the status is `incomplete`, and the caller gets a
  result rather than an exception. For E2E, extend the real-Rust test with `memory_char_limit` set
  small in the temp `config.yaml`, so the real store refuses (AGENTS.md: real path, temp
  `HERMES_HOME`).

---

## Constraints for the fix tickets

### HER-16, duplicate check

The key is the normalized text (`" ".join(text.casefold().split())`, already at
`agent/compaction_memory_extraction.py:100-103`). A candidate is a duplicate when its normalized
`"{Category}: {body}"` or its normalized `body` alone is a key of a non-empty stored content.
Drop the `endswith` test (`:104`), and skip rows whose normalized content is empty when building
`by_content`. Accepting the bare body keeps the old intent, catching records stored without a
category prefix, without suffix matching. This is what Decision A, rule 3 and Decision B, rule 5
rely on to keep re-runs idempotent.

Test: with stored `"Decision: use tabs"` and `""`, the candidates `"Decision: never use tabs"` and
`"Decision: use SQLite"` are both stored, and `"decision:  USE tabs"` is a duplicate.

### HER-17, generated user-role rows: existing generic markers

Use the mechanisms the code already owns, not new text matching:

| Mechanism | Where | What it marks |
|---|---|---|
| `user_originated_turn_view` / `is_user_originated_turn` / `split_user_originated_turn` | `agent/context_compressor.py:5592, 5671, 5552-5589` | The documented predicate: "True for human-authored user turns (not compaction scaffolding); dispatchers must use this, not a bare role check" (`:5672`). Returns the live typed projection, or `None`. Already used by `turn_context.py:265-316`, `turn_iteration_prep.py:36-38`, `session_persistence.py:112`, TUI and gateway. |
| `COMPRESSED_SUMMARY_METADATA_KEY = "_compressed_summary"` plus a content fallback | `agent/context_compressor.py:303, 4255-4260, 5496-5501` | Summary and handoff rows. The content fallback exists because "SessionDB drops `_`-metadata" (`:345`). |
| `display_kind`: any value except `steer` is synthetic; `steer` keeps "full user authority" | `agent/context_compressor.py:5567-5570`; `STEER_DISPLAY_KIND` at `agent/prompt_builder.py:569` | Notifications (`gateway/response_filters.py:33`), hidden scaffolding, failed-turn notices (`agent/turn_failure_copy.py:48`). `/steer` rows are kept. |
| `_is_synthetic_compression_user_turn` content sentinels | `agent/context_compressor.py:4216-4239` | Continuation markers, recovery nudges, background-process notices, todo snapshot. |
| `_EPHEMERAL_SCAFFOLDING_FLAGS` / `_SYNTHETIC_USER_FLAGS` | `agent/session_persistence.py:36-44`; `agent/conversation_compression.py:2261-2279` | In-memory recovery nudges. Ephemeral ones are never persisted. |
| Skill scaffold prefixes and `extract_user_instruction_from_skill_message` | `agent/skill_commands.py:41, 57, 100-114`; used by `agent/memory_manager.py:462-464` | Skill-command bodies. Recovers only the user's typed instruction. |
| `MODEL_ONLY_DISPLAY_METADATA_KEY` | `agent/context_compressor.py:310` | Micro-compaction merge of adjacent user turns: user-typed text, duplicated. |

Rule: a row contributes text only if `view = user_originated_turn_view(row)` is not `None`. The
text is `extract_user_instruction_from_skill_message(text_of(view))`, and is skipped when that
returns `None`.

- The view keeps typed text and `/steer` rows (`agent/context_compressor.py:5570`; repro above).
- The in-flight replay row restates the user's own text verbatim
  (`agent/context_compressor.py:4789-4810`). It is the user's text, not generated text, and exact
  dedupe makes it a no-op. Its header line never matches the candidate regex. No separate
  exclusion is needed; HER-17's wording should be updated to say this.
- Gap found: `extract_user_instruction_from_skill_message` passes gateway auto-load skill rows
  (`_AUTO_LOAD_PREFIX`) through unchanged (repro), so skill bodies would be scanned. The same gap
  affects memory prefetch (`agent/memory_manager.py:467`). Fix it in that function by cutting after
  the last `_SKILL_DIR_NOTE_END`, the logic `_describe_auto_loaded_skill_turn` already uses
  (`agent/skill_commands.py:117-140`) but without whitespace collapsing, because candidates are
  line-anchored. This is one owner for the whole bug class.
- If the HER-17 repro finds a generated row the view keeps, fix `_is_synthetic_compression_user_turn`
  (the single owner), not the extractor.

Test: summary (metadata and content-only), continuation, notification, hidden and auto-load
skill-body rows give no candidates. A plain row, a `/steer` row, a summary carrier's live
part and a skill-command instruction each give theirs.

### HER-20, cascade

Compatible as is. Decision A changes no column, and `session_id` stays the session whose rows were
compacted. Copy by named columns as HER-20 specifies.
