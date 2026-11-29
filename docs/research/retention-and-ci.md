# Review-queue transcript retention (HER-13) and memd CI checks (HER-14)

Research note. HEAD `4101bb0a83`, upstream baseline `f42f579cf8`. Primary sources: this repo's
source and workflow files, plus the official SQLite docs. All repros ran in the session scratchpad
with a temporary `HERMES_HOME`/`HOME`/`USERPROFILE`. The real profile and daemon were never touched,
and no transcript contents were printed (a synthetic canary string was used instead).

---

## A. HER-13: how long `review_queue.sqlite3` keeps snapshots, and what removes them

### Facts

- **Where the snapshot is stored.** `ReviewJobs.enqueue` serializes the full message list into
  `review_jobs.snapshot TEXT NOT NULL` (`agent/review_jobs.py:72-92`). The file is
  `<profile home>/review_queue.sqlite3` (`review_jobs.py:35`). The home comes from
  `Path(agent._session_db.db_path).parent` (`agent/review_scheduler.py:85-86`).
- **Nothing ever removes it.** There is no `DELETE FROM review_jobs` anywhere. The only DELETEs touch
  `review_foreground` (`review_jobs.py:127,151`). `finish()` sets `status='completed'` and leaves
  `snapshot` alone (`review_jobs.py:184-185`).
  **Repro** (`scratchpad/repro_retention.py`): enqueue → claim → finish leaves the
  status as `completed` and the canary still inside `snapshot`.
- **Connection defaults.** `journal_mode=delete` (rollback journal, not WAL) and `secure_delete=0`.
  Neither is set in `connect()` (`review_jobs.py:58-70`).
- **Dedup depends on the row staying.** `dedup_key` is `UNIQUE`, and `enqueue` uses
  `INSERT OR IGNORE` (`review_jobs.py:75-93`). A terminal row therefore still suppresses a re-enqueue
  of the identical (session, flags, route, snapshot) job.

### Job states and which ones need the snapshot

| State | Entered by | Leaves to | Snapshot needed? |
|---|---|---|---|
| `pending` | `enqueue` (`:88`), `defer` (`:164`) | `running` via `claim` | **yes**, read after every claim (`review_scheduler.py:180`) |
| `running` | `claim` (`:143`), lease `LEASE_SECONDS=90`, renewed by `heartbeat` (`:155`) | `completed`, `retry-pending`, `permanently-failed`, or `pending` (defer) | **yes**: a retry re-reads it |
| `retry-pending` | `_failed` with `transient and attempts<=max_retries` (`:114-120`); an expired lease is recovered in `claim` (`:128-131`) | `running` | **yes** |
| `completed` | `finish` without error (`:184`) | none (`TERMINAL`, `:20`) | **no** |
| `permanently-failed` | `_failed` when not retryable (`:119`) | none | **no** |

After a terminal transition nothing reads the snapshot. `count`/`next_wake` exclude `TERMINAL`
(`:105,194`), `get()` without `snapshot=True` skips the column (`:108`), and
memory-write receipts live in the memd store, not here (`agent/inline_tool_executors.py:148-161`,
`memd/clients/python/native_store.py:105-106`).

### Interaction with session deletion

- A user deleting a session goes through `SessionDB.delete_session`, `delete_sessions` or
  `prune_sessions`. Each one collects `removed_ids` (delegate children included) and then runs
  `_remove_session_files` per id (`hermes_state_sessions.py:1715-1759, 1788-1830`;
  `hermes_state_maintenance.py:301-332`). The docstring of `_remove_session_files` explains why:
  snapshots of deleted sessions "can carry plaintext secrets (#20334, #60207)"
  (`hermes_state_sessions.py:1682-1686`). **The review queue is the one transcript copy those
  paths miss.**
- `delete_moved_session` (`hermes_state_profile_repair.py:243`) gives up a session to another profile.
  A queued review in the source profile would then write memory into the wrong profile.
- Other session-delete paths only remove sessions that have no messages (`delete_session_if_empty`,
  `delete_empty_sessions`, `prune_empty_ghost_sessions`). A review job needs messages, so these
  paths can never hold a snapshot.
- Deleting a running job's row also stops a late worker. `owned()` turns False, so the
  memory tool raises "Background review lease expired" (`inline_tool_executors.py:152-153`), and
  `finish()` returns early when the row is missing (`review_jobs.py:175-179`).

### Existing retention config

`sessions.auto_prune: true`, `sessions.retention_days: 90`, `vacuum_after_prune`,
`min_vacuum_interval_days` (`hermes_cli/config_defaults.py:2275-2308`). These are run by
`maybe_auto_prune_and_vacuum` (`hermes_state_maintenance.py:400-489`).
Precedent for `secure_delete`: `hermes_cli/kanban_db_connect.py:658` (`PRAGMA secure_delete=ON`).

### SQLite secure deletion (official docs, https://www.sqlite.org/pragma.html)

- With secure_delete on, the docs say SQLite "overwrites deleted content with zeros". The default
  is normally off.
- `FAST` "leav[es] forensic traces on freelist pages".
- The docs say to "enable the secure_delete pragma prior to performing the delete or update, or else
  run VACUUM after".
- With auto_vacuum off, freed pages "are added to a 'freelist' and reused"; the file does not shrink.
- **Repro, same script.** Overwrite a large snapshot with `''`, then check whether the canary bytes are
  still in the file: OFF = still present, FAST = still present, **ON = gone**.

### Options

1. **TTL** (a new `review_queue.retention_days`). Adds a magic number and leaves a deleted
   session's transcript in place for the whole TTL. Rejected.
2. **Delete the row at the terminal transition.** This loses dedup: an identical job could be re-queued.
3. **Clear the snapshot at the terminal transition, and delete rows when their session is deleted.**
   Both rules are state-based. Metadata rows inherit `sessions.retention_days` automatically, because
   `prune_sessions` deletes the session. No new setting is needed.
4. **Pull-reconcile** against `state.db` at claim time. A deleted session's transcript would stay
   until some agent next runs the scheduler (possibly weeks). It also couples to the state.db schema.
   Rejected.

### Chosen approach (option 3) and exact rules

- **R1. Snapshot present ⇔ status not in `TERMINAL`.**
  - In `finish()` (success branch) and in `_failed()` when the new status is `permanently-failed`,
    set `snapshot=''` in the same UPDATE.
  - The column is `NOT NULL`, so the schema does not change.
  - `pending`/`retry-pending`/`running`/`defer` keep the snapshot, because they need it.
- **R2. A job lives no longer than its session.** Add
  `purge_review_jobs(home, session_ids)` to `agent/review_jobs.py`.
  - It opens the queue only if the file exists, so it never creates one. It then runs
    `DELETE FROM review_jobs WHERE session_id IN (...)`.
  - Call it from the three delete paths and from `delete_moved_session`, next to the existing
    per-id `_remove_session_files` loop. One small helper (e.g. `_after_sessions_removed(sessions_dir,
    ids)`) can replace those loops. It does both jobs and runs even when `sessions_dir is None`.
  - Use home = `Path(self.db_path).parent` (the rule in `agent/AGENTS.md`).
- **R3. Scrub on write.** In `ReviewJobs.connect()`, run `PRAGMA secure_delete=ON` on every
  connection. It must be ON, not FAST.
- **R4. Clean up existing installs once, by state, not by a flag.** In `ReviewJobs.__init__`, run
  `UPDATE review_jobs SET snapshot='' WHERE status IN ('completed','permanently-failed') AND
  snapshot<>''`.
  - If `rowcount>0`, run `VACUUM` after the transaction commits. `VACUUM` cannot run inside the
    `BEGIN IMMEDIATE` wrapper. It purges pages freed before R3 existed.
  - Later opens match zero rows, so the VACUUM never repeats. That makes it naturally one-shot.
- **What remains.** Terminal metadata rows (ids, route, error class, usage). They contain no
  transcript, and R2 bounds them by `sessions.retention_days`. Sessions with no `state.db` row keep
  tiny metadata rows. That is acceptable, and those rows never hold a transcript.

**Files to change:** `agent/review_jobs.py`, `hermes_state_sessions.py`,
`hermes_state_maintenance.py`, `hermes_state_profile_repair.py`, and the tests below.

### Invariant tests (`tests/agent/test_review_scheduler.py`, `tests/hermes_state/`)

1. **Drive one job to each terminal state; keep one in `retry-pending`.**
   - For every row: `bool(row["snapshot"]) == (row["status"] not in TERMINAL)`.
   - The canary bytes must not appear in `review_queue.sqlite3`.
   - Show it red on base first.
2. **Real `SessionDB` in a temp `HERMES_HOME`.** Enqueue jobs for sessions A and B, claim A, then
   `delete_session(A)`. Expect:
   - no row with `session_id=A`
   - `jobs.owned(A_job, owner)` is False
   - B's job is unchanged

   Repeat through `prune_sessions` (parametrized over the delete path).

---

## B. HER-14: which memd checks CI should run

### Facts

- **memd never runs in CI today.** `.github/workflows/rust-tests.yml` runs `cargo test --lib` only in
  `apps/bootstrap-installer/src-tauri`. Yet `_is_rust` matches any `.rs` or `Cargo.toml`/
  `Cargo.lock` (`scripts/ci/classify_changes.py:148-153, 205-210`). A memd Rust change therefore
  triggers the lane and goes **green over zero memd coverage**.
- **pytest skips `memd/tests`.** `pyproject.toml:857` has `testpaths = ["tests"]`, so the python lane
  (`tests.yml` → `scripts/run_tests.sh`) never collects `memd/tests`.
  `tests/agent/test_compact_initial_context_rust_e2e.py:23,108-111` expects a Windows
  `memd/target-gnu/release/memd.exe` plus ONNX and skips without them.
- **`memd/tests` has no conftest.** The autouse `_isolate_hermes_home` fixture in `tests/conftest.py`
  does not apply there. The repro run populated the temp `HERMES_HOME` (SOUL.md, memories/, ...), so
  without an explicit `HERMES_HOME` these tests write to `~/.hermes`.
- **`run_tests.sh` drops `MEMD_BIN`.** It runs under `env -i` with an explicit allowlist
  (`scripts/run_tests.sh:160-168`), and `MEMD_BIN` is not on it. The tests then fall back to
  `memd/target/debug/memd[.exe]` (`memd/tests/test_persistent_client.py:29`), which is the default
  cargo output for `--manifest-path memd/Cargo.toml`.
- **Cargo features.** The workspace is `memcore` + `memd` (`memd/Cargo.toml`).
  `default = ["local-fastembed"]` pulls `fastembed`/`ort` with `load-dynamic`. Model tests are
  `#[ignore]`/`cfg(feature)`-gated (`memcore/src/embedding.rs`, `memcore/tests/sqlite_storage.rs`).
  `--synthetic` and `--mock` need no model (`memd/src/main.rs:74-111`). The README documents the
  no-ONNX command (`memd/README.md:45`). `Cargo.lock` is committed, so `--locked` works.
- **Python tests that need more than the synthetic daemon:**
  - Real-model client tests skip unless `MEMD_TEST_MODEL_DIR` and `MEMD_TEST_ORT_DYLIB` are set
    (`test_persistent_client.py:189-196`).
  - Named-pipe tests run only on Windows; Unix-socket tests only on POSIX. So **each OS covers a
    different transport**.

### Hermetic repro (Windows host, scratchpad target dir, offline)

- `cargo test --manifest-path memd/Cargo.toml --workspace --no-default-features --locked`:
  20 + 12 + 3 passed, 0 ignored, about 87 s cold. No ONNX or model is needed; a C compiler is needed
  for bundled SQLite/sqlite-vec. Locally this needed the GNU toolchain because the host has no MSVC.
  `windows-latest` ships MSVC; repo evidence is the cargo use in `bootstrap-installer-build.yml`.
- `cargo test` did **not** leave `debug/memd.exe`. An explicit
  `cargo build -p memd --no-default-features --locked` did.
- `pytest memd/tests` with that binary: **46 passed, 7 skipped** (Unix-socket + real-model), about 36 s.

### Options

1. Add `memd/tests` to `testpaths`. Rejected: every Python job would then need a Rust build, and
   tests fail (an assert, not a skip) when the binary is missing.
2. List individual tests in a workflow. Rejected: not generic, and it rots.
3. **A path-based `memd` lane** running Rust + Python on ubuntu + windows, with no model.
4. Add a real-model job. Rejected for now: it downloads an approximately 80 MB model/ORT at CI time
   (`memd/scripts/fetch_models.sh`). Leave it as a manual or opt-in job.

### Chosen approach (option 3) and exact rules

**Classifier (`scripts/ci/classify_changes.py`).**
- New lane `memd` = `any(f.startswith("memd/") for f in files) or python_prod`.
  `memd/tests` imports core modules (`agent.*`, `run_agent`, `plugins.memory`, `hermes_constants`),
  so a core change can break them. Being fail-open matches the module contract.
- Add `ret["memd"] = True` to the empty-diff / `.github/` branch.
- Export the lane from `.github/actions/detect-changes/action.yml` and the `detect.outputs` in `ci.yaml`.

**Workflow `.github/workflows/memd-tests.yml`** (`workflow_call`, `permissions: contents: read`):
- Matrix `os: [ubuntu-latest, windows-latest]`. Use standard labels: the upstream `*-32-core`
  larger runners are org-specific and unverified for this fork.
- Steps:
  - `actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd # v6.0.2`
  - `actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0`, keyed on
    `hashFiles('memd/Cargo.lock')`
  - `cargo test --manifest-path memd/Cargo.toml --workspace --no-default-features --locked`
  - `cargo build --manifest-path memd/Cargo.toml -p memd --no-default-features --locked`
  - `./.github/actions/setup-pm` with `test-environment: 'true'`
  - `scripts/run_tests.sh memd/tests` (positional roots are supported, `run_tests_parallel.py:277-300`)
- Every SHA above is reused verbatim from existing workflows, per the pinning rule in root `AGENTS.md`.
  No new third-party action. Rust is preinstalled on the hosted images, as `rust-tests.yml` already
  assumes.

**`ci.yaml`.**
- Job `memd-tests: needs: detect, if: needs.detect.outputs.memd == 'true'`.
- Add it to `all-checks-pass.needs`.

**`memd/tests/conftest.py`.** An autouse fixture: `monkeypatch.setenv("HERMES_HOME", tmp_path/".hermes")`.
This mirrors the root rule "tests must not write to `~/.hermes`".

**Files to change:** `scripts/ci/classify_changes.py`, `.github/actions/detect-changes/action.yml`,
`.github/workflows/ci.yaml`, new `.github/workflows/memd-tests.yml`, new `memd/tests/conftest.py`,
`tests/ci/test_classify_changes.py`. Workflow edits trip `ci_review`, so a maintainer label is required.

### Invariant tests

1. **`tests/ci/test_classify_changes.py`:** for any path `p` under `memd/`, `classify([p])["memd"]`
   is true, and every path with `python_prod` also gets `memd`. That is a relationship, not a list.
2. **`memd/tests/conftest.py` guard:** during any memd test,
   `get_hermes_home()` resolves under `tmp_path`, never under `Path.home()/".hermes"`.
