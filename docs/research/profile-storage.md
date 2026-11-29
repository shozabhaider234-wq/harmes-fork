# Per-profile memd storage and moving data out of the shared database (HER-10)

Researched 2026-11-28 against HEAD `4101bb0a83`. Primary sources: this repo's Python and
Rust code, `memd/protocol.md`, Microsoft Win32 docs, Linux man pages, SQLite docs.
"Verified" means a repro run in the session scratchpad (synthetic engine, temp databases,
unique pipe names, no real profile or daemon touched). "Code" means read from source, not
run. "Inference" marks reasoning that the sources do not state.

## 1. What actually happens today

| Claim | Status | Evidence |
|---|---|---|
| Windows default endpoint is the constant `pipe:hermes-memd`; Unix default is `unix:<home>/memd/memd.sock` | Code | `memd/clients/python/hermes_bridge.py:122-126` |
| `_ensure_daemon` returns as soon as anything answers `ping` | Code | `hermes_bridge.py:228-235`, repeated under the lock at `:255-261` |
| `ping` returns only `{"status":"ok"}`, with no store, model or binary identity | Code | `memd/crates/memd/src/lib.rs:404`; `memd/protocol.md:44` |
| Each profile's `store_path` defaults to its own `<home>/memd/memories.db` | Code | `hermes_bridge.py:206`, `:238` |
| So on Windows the **first** profile to start a daemon decides which DB every profile writes to. Later profiles' `store_path`, `model_dir` and `daemon_path` are never used | Inference from the rows above | — |
| Records are namespaced `"<namespace>:" + sha256(hermes_home_key(home))`, plus a `:user` sibling; `access_scope="private"`; `agent_id` from config | Code | `hermes_bridge.py:64-65`, `:320-321`, `:333-334`; `native_store.py:24-25` |
| `post_setup` keeps an existing `endpoint` and `store_path` (a test enforces this) | Code | `hermes_bridge.py:211-218`; `memd/tests/test_provider_setup.py:27-41` |
| A daemon serves only the store it was launched with | Code + verified | `memd/crates/memd/src/main.rs:85-105`; repro step 4 |

**Consequence (inference, not reproduced through the full bridge):** the problem is
worse than "one shared DB". The daemon dies at reboot, and then whichever profile starts
first opens *its own* file. So one profile's records end up split across several
profiles' `memories.db` files, depending on boot order. Records written during one boot
are invisible during a boot where another profile's daemon won the race. A single-profile
user is not affected.

Two related sharing paths:

- `hermes profile create --clone-all` copies `memd.json` and `memd/`. Only `state.db`,
  sessions, backups, snapshots, checkpoints and cron are excluded
  (`hermes_cli/profiles.py:84-87`). The clone therefore inherits the source's **absolute**
  `store_path`, which points into the source home, plus the legacy endpoint.
- `post_setup` writes the same absolute paths into `config.yaml`
  (`hermes_bridge.py:222-223`). Nothing reads them back: `_config` reads only `memd.json`
  (`:104-107`).

## 2. Transport facts

- **Unix:** the socket path comes from the home directory, so it is already per profile.
  `serve_unix` binds, then sets mode `0600` (`lib.rs:608-627`). It never unlinks a stale
  socket, so after a crash `bind` fails with EADDRINUSE ("the filesystem socket object
  already exists"). Linux `sun_path` is 108 bytes, which limits long homes
  ([unix(7)](https://man7.org/linux/man-pages/man7/unix.7.html)). This is a separate bug
  and could not be tested on this machine.
- **TCP:** loopback only, development only, with no per-user access control
  (`lib.rs:579-606`, `protocol.md:36`). The tests use `tcp:` endpoint overrides in
  `memd.json` (`memd/tests/test_hermes_bridge.py:29`), so an explicit `endpoint` override
  must stay supported.
- **Windows pipe server** (`memd/crates/memd/src/windows_pipe.rs`):
  - It uses std threads and `windows-sys` 0.61.2 (`memd/Cargo.lock:1235-1236`). **There is
    no Tokio in `Cargo.lock`**, so the Tokio `ServerOptions` notes in the earlier pipe
    research do not apply.
  - The DACL is SDDL `D:P(A;;GA;;;<current user SID>)`: protected, with one ACE
    (`:43-96`, tested at `:168-183`).
  - `FILE_FLAG_FIRST_PIPE_INSTANCE` is set on the first instance, and
    `PIPE_REJECT_REMOTE_CLIENTS` on every instance (`:117-136`).
  - Names are limited to `[A-Za-z0-9._-]` (`:100-109`). The Python client applies the
    same rule (`named_pipe.py:14-15`).
  - **Verified:** a second `memd --pipe <same name>` exits with code 1 and "Access is
    denied" (os error 5).
- **Windows pipe client** (`named_pipe.py:38`): it calls `CreateFileW(path, GENERIC_READ|WRITE, 0, NULL, OPEN_EXISTING,
  FILE_FLAG_OVERLAPPED, NULL)`. It sets no `SECURITY_SQOS_PRESENT` flag, so the server may
  impersonate the client at `SecurityImpersonation`. The client also never checks who the
  server is
  ([CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew),
  [Impersonating a named pipe client](https://learn.microsoft.com/en-us/windows/win32/ipc/impersonating-a-named-pipe-client)).
  `FILE_FLAG_FIRST_PIPE_INSTANCE` protects the server, not clients
  ([CreateNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createnamedpipea)).
  Pipe names are case-insensitive and up to 256 characters
  ([Pipe names](https://learn.microsoft.com/en-us/windows/win32/ipc/pipe-names)).

## 3. Migration building blocks already in memd (no new protocol needed)

There is no export or import operation. The usable pieces are:

- **`inventory(scope)`:** returns complete records in rowid order and refuses search
  filters (`memd/crates/memcore/src/sqlite.rs:450-461`).
- **`compare_exchange(scope, expected, desired)`:** a single IMMEDIATE transaction
  (`sqlite.rs:464-520`). It returns `false` and writes nothing if the inventory changed
  in the meantime. It rejects IDs that already exist outside the scope.
  - **Verified:** a stale `expected` returns `false`, and a concurrent "late write"
    survives.
- **Read-only SQLite read of the `memories.payload` column:** this works from Python
  without sqlite-vec, even while a daemon holds the database in WAL mode. **Verified:**
  the payloads equal `inventory`. Any statement that touches `memory_vectors` fails with
  `no such module: vec0`.
  - So Python can **read** a peer DB file but cannot **delete** from it: the delete
    trigger `memories_vectors_ad` needs vec0 (`sqlite.rs:294-296`). Deletes must go
    through a daemon.
- **Two daemons on one DB file:** **verified** to work. Writes made through one daemon
  are visible through the other (WAL, `busy_timeout` 5000, `sqlite.rs:266-272`).

Fidelity gaps found when using `compare_exchange` as an import (all **verified**):

1. **`updated_at` is overwritten.** Every changed or new record goes through
   `entry.set_content(...)` (`sqlite.rs:479`), which sets `updated_at = now`
   (`memd/crates/memcore/src/types.rs:178-182`). `created_at` survives. `updated_at` is
   read by `core_profile.py:85` and `:119`. The `store` operation is worse: it rebuilds
   the entry with `MemoryEntry::new`, so both timestamps are lost (`lib.rs:136`).
2. **Supersession links fail in source order.** Records are validated one at a time
   (`sqlite.rs:361`, `:427-434`). An older record that has `superseded_by` pointing at a
   newer one fails with "superseding memory does not exist" when inserted in source
   (rowid) order. Inserting targets first succeeds but changes rowid order. Rowid order
   is what the native store shows as the MEMORY.md entry order (`native_store.py:34-37`).
3. **Embeddings are recomputed, not copied.** They are derived data: vector scores after
   re-embedding equal the source's (verified, synthetic engine). This also makes moving
   data immune to differences in `embedding_space` between files (`sqlite.rs:280-292`).
4. **Request size:** `expected` and `desired` must fit together in a 1 MiB request
   (`protocol.md:5-10`). An inventory over the limit already fails visibly today. The
   migration must fail the same way and leave the data in place.
5. **Duplicate content:** `UNIQUE(namespace,access_scope,agent_id,kind,normalized_text)`
   (`migrations/001.sql`). The same fact remembered in two boots cannot be inserted
   twice.

Rows that must move are the complete payloads in **both** scopes (`ns` and `ns:user`).
Each carries `source_ref`, `session_id`, metadata (write origin and provenance),
`superseded_by`, `expires_at` and both timestamps. `source_ref` URIs embed the profile
identity (`hermes_bridge.py:68-74`). Copying the payload unchanged keeps saved-session
links working.

## 4. Options

| Option | Data | Bug fixed? | Cost / risk |
|---|---|---|---|
| A. Derive endpoints only for new profiles (existing `memd.json` keeps `pipe:hermes-memd`) | untouched | No: existing profiles keep the boot-order split | ~10 lines. Leaves the reported bug for every current user |
| B. Derive endpoints for everyone, move nothing | B's records stranded in other files | Yes | **Breaks** "saved sessions keep working". Rejected |
| **C. Derive locations for everyone, and each profile automatically pulls its own rows from peer DB files** (read-only read, CAS into its own daemon, custody ledger; removal only by a later user command, see 5.2) | copied and verified; removed only on request | Yes | ~250 lines. Stateless retry, no new operation |
| D. Explicit one-shot command that starts a temporary memd on each source DB, then copies, verifies and deletes in one actor | moved | Yes, but only after the user runs it | Until it runs, data is invisible (as in B). Loads the model once per source file |
| E. One multi-tenant daemon per OS user, routing per profile | stays | Yes | Saves RAM (one model, ~135 MB startup / ~228 MB peak RSS per daemon, `memd/VALIDATION.md:56-58`). Needs a protocol change and couples profiles. Revisit only if many profiles run memd at once |
| F. Copy the whole file with the SQLite backup API (page copy, [backup](https://www.sqlite.org/backup.html)) | exact copy | Partly | Only valid when the target file is absent. Cannot merge, and carries foreign rows. Rejected as a general rule |

Honest comparison of A against C: A has zero data risk but keeps users in the split
state. A is effectively "do nothing" for every profile that exists today. C is the only
option that fixes existing users without a manual step.

## 5. Chosen design (C), after cutting

Things I drafted and then removed:

- **Identity in `ping`:** unnecessary once the name is derived from the home. Under
  first-instance, only that profile, or a deliberate manual launch, can serve that name.
- **A migration-done marker:** the pull is cheap (an indexed read per peer file), so it
  runs statelessly on each primary initialize.
- **Stopping the orphaned legacy daemon:** it is harmless and disappears at reboot.
- **Pipe hardening:** moved to a separate ticket (section 9).

### 5.1 Locations: one rule, computed at use time, never persisted

- `identity = profile_identity(home)`, which already exists: 64 lowercase hex characters
  of `sha256(hermes_home_key(home))`.
- Endpoint: on Windows `pipe:hermes-memd-<identity>`, otherwise
  `unix:<home>/memd/memd.sock` (unchanged). The transport only decides how the identity
  is rendered. The pipe namespace is global, so the name must carry the identity. A Unix
  socket lives inside the home, so the path already does.
- Runtime files (`memories.db`, the binary, the model, the ONNX runtime) come from
  `<home>/memd/...`.
- `memd.json` keeps only behaviour settings, plus an optional explicit `endpoint` for
  manual or development deployments and tests.
- The legacy literal `pipe:hermes-memd`, and the setup-written keys `store_path`,
  `daemon_path`, `model_dir` and `ort_dylib`, are ignored as live locations. A legacy
  `store_path` becomes a migration source.
- `post_setup` stops writing these keys to `memd.json` and `config.yaml`. This fixes the
  `--clone-all` sharing as well.
- Trade-off: a custom `store_path` (`memd/INTEGRATION.md:88-91`) is no longer a live
  location. Its rows are pulled into the profile DB instead.
- No new `HERMES_*` variables.

### 5.2 Behaviour rules

**Pull (run by profile P)** runs in `initialize` when `agent_context == "primary"`, once
per process per `hermes_home_key`, after P's own daemon answers.

1. **Source files:** for every live profile home H (the default home plus
   `profiles.py::_iter_named_profile_dirs(live_only=True)`, `:395`), take
   `H/memd/memories.db` and any legacy `store_path` in `H/memd.json`. Then add P's own
   legacy `store_path`. Drop missing files and anything that is the same file as P's DB
   (`os.path.samefile`).
2. **Read:** for each scope S in (`ns`, `ns:user`), open each source read-only:
   `file:<path>?mode=ro`, then
   `SELECT payload ... WHERE namespace=? AND access_scope='private' AND agent_id=? ORDER BY rowid`.
3. **Ledger:** `<home>/memd/custody.json` holds the IDs P has taken custody of. Before
   copying, add every source ID already present in P's inventory to the ledger, so a
   crash after a commit can never cause a re-import.
4. **What to copy:** source records minus the ledger, minus P's inventory. Drop a record
   whose normalized content already exists in P's inventory. Point any `superseded_by`
   that referenced the dropped record at the surviving ID. This is the store's own
   documented "duplicates do not merge provenance" rule.
5. **Copy:** `compare_exchange(S, T, T + to_copy)` in source order, where T is P's
   inventory for S. On `false`, re-read and retry at most 3 times, then give up until the
   next start.
6. **Verify, then record:** re-read the inventory and confirm that every copied payload
   matches exactly. Only then add the copied IDs to the ledger with an atomic
   temp-file-plus-`os.replace` write.

**No automatic purge (correction, HER-29).** An earlier version of this section had P
delete, in the same pass, every row of peer Q whose ID was in Q's ledger. That is unsafe
and was not built. The ledger records only IDs: P's copy may be a newer version of a
listed record, a duplicate that Q never stored under that ID, or the only surviving copy
after Q deleted it or restored an older database. The move deletes nothing.

Removal is the user-run `hermes memd reclaim [--apply]` (preview by default). A ledger
entry is necessary but not sufficient: Q's database must also hold the same ID in the
same scope with an identical payload, no kept row may point to the record through
`superseded_by`, and the records are saved to a recovery file before an atomic delete.
Full rules: `memd/INTEGRATION.md`, "Removing the old copies".

**Idempotency and failure**

- Each copy is one SQLite transaction (`synchronous=FULL`). An interrupted run leaves
  either the old state or the new state. Until a reclaim, the rows exist in two files,
  and only the owning profile reads its namespace.
- A re-run is a no-op.
- A record P deleted after import stays in P's ledger, so it is never resurrected.
- Old clients still writing through the orphaned legacy pipe are handled: CAS fails
  closed, so un-ledgered rows survive and are pulled on P's next start.
- Any exception, including an oversized inventory, an unreadable file or a lock timeout,
  is logged as one warning. Nothing is deleted, and P runs normally on its own DB.
- Subagents never migrate.

### 5.3 Small Rust fix (same operation, same schema, no protocol change)

In `SqliteStore::compare_exchange`:

- (a) For records with no `previous`, refresh the search text without touching the
  timestamps. Validation already enforces `updated_at >= created_at`
  (`sqlite.rs:97-99`).
- (b) Validate supersession once after all batch rows are written, not per row.

Both fixes make a batch able to express a valid end state, and they make a copy exact.
Add a `protocol.md` sentence: "inserted records keep their supplied timestamps".

## 6. Files to change and size

- `memd/clients/python/hermes_bridge.py`: derived locations, legacy-key handling in
  `_config` and `post_setup`, and a migrate call in `initialize`. About +40/−30.
- New sibling `memd/clients/python/profile_storage.py` with pull and ledger.
  About 120 lines.
- `memd/crates/memcore/src/sqlite.rs` (+ `types.rs`, making the search-text refresh
  `pub(crate)`). About +15/−5.
- `memd/protocol.md`, `memd/INTEGRATION.md`; update
  `memd/tests/test_provider_setup.py`, which currently asserts that an endpoint and
  store_path are preserved.
- **Total: about +250/−40.**

## 7. Invariant tests (two)

1. **Locations follow the home.** For two temp homes A and B: `endpoint(A) != endpoint(B)`,
   each is stable across calls, and each runtime path lies under its own home. B's
   `memd.json` is copied from A (as `--clone-all` does, including the legacy endpoint and
   A's `store_path`), and B still resolves to B. The test asserts relationships, not
   values, and is host-independent.
2. **Move without loss and without resurrection.** The test uses the real `memd`
   binary, `--synthetic` and loopback `--tcp`. Seed A's DB with B-scope records:
   timestamps, a `superseded_by` link pointing at a later row, provenance, and a `:user`
   record. Run B's pull. Assert:
   - B's inventory equals the seed (full payload, same order);
   - A's database is unchanged (no automatic purge);
   - a re-run changes nothing;
   - deleting a record in B and re-running does not bring it back.

   Proven red on base by gaps 1 and 2 in section 3.

## 8. Not testable on this machine

- Unix socket behaviour (stale socket, `sun_path` length), macOS, Linux.
- Squatting by a second Windows account.
- RSS of N daemons under the multiplex gateway.
- Real ONNX embedding determinism across machines (it does not matter, since vectors
  are recomputed).
- A live old-version Hermes process during the move. The CAS race was simulated only.
- Full bridge-level reproduction of the boot-order split.

## 9. Pipe hardening: separate ticket

This change does not weaken anything. A constant name was already more predictable than
a hashed one, and the DACL, first-instance and reject-remote settings stay as they are.
A follow-up ticket should cover:

- client `SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION`;
- a client check that the server PID's token user SID equals the client's own
  (`GetNamedPipeServerProcessId`, where it is unconfirmed whether this works on a client
  handle);
- optionally adding SYSTEM or the logon SID to the DACL;
- unlinking stale Unix sockets.

These protect against another local user squatting the name first. That risk exists
today and is unrelated to storage placement.

The repro script (`repro_migration.py`) was a throwaway in the session scratchpad and is not committed.
