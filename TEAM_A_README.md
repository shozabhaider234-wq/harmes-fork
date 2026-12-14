# Team A: persistent memory and context architecture

**The memory architecture is frozen (December 2026), with decoupled storage as the final configuration.** The first six
sections below describe what is retained and how to run it; section 0 states what the last validation changed. The
sections after "Stage history" record earlier stages and are out of date where they differ.

## 0. Final architecture: decoupled storage (validated December 2026)

Semantic memory has two tiers in one table. **Standing** facts (rules, preferences, constraints, the user profile, pinned
facts) are small, count against the unchanged 2,200 / 1,375 character budgets and are the only ones listed in the 1,500
token startup snapshot. **Retrievable** facts are stored and searched by every path (prefetch, hybrid recall,
`memd_memory` recall/list/history, reviewer candidates) but never listed at startup. A write that does not fit the
standing budget is stored as retrievable instead of being parked as a "memory full" proposal. The tier is `metadata.tier`
on the same record, so changing it is a metadata operation that keeps the ID. Details, schema, policy and results:
`docs/research/decoupled-memory-storage-architecture.md`.

| Setting | Value | Where |
|---|---|---|
| `decoupled_storage` | `true` | `memd/optimized/memd.json` |
| standing semantic / user budget | 2,200 / 1,375 characters (unchanged) | `memory.memory_char_limit`, `user_char_limit` defaults |
| total semantic / user storage | 200,000 / 100,000 characters | `semantic_storage_chars`, `user_storage_chars` |
| startup snapshot | 1,500 tokens (unchanged) | `compact_initial_context` |
| prefetch, explicit retrieval, lean review, FTS5 history, procedural learning | unchanged | |

**Measured** (4 matched arms, 4 held-out histories, 2 repetitions, 48 objectives per arm, `gpt-6-luna`): decoupled 43/48
correct, frozen 41/48, capacity x2 43/48, original 35/48; total tokens 8.73M against 9.98M frozen; tokens per success
203k against 243k frozen; startup snapshot 282 tokens on average (307 at most) and the single tool kept in 8/8
histories; 0 parked capacity proposals against 191 frozen. **With four distinct histories none of the differences between
decoupled, frozen and capacity x2 is statistically established** (exact sign-flip over histories, smallest possible
p = 0.125; the token difference has the same sign in 3 of 4 histories). The adoption rests on reliability, bounded
startup and no regression, not on a demonstrated accuracy gain. RAM equals frozen within 1 to 3% (1, 5 and 10 agents,
isolated and shared daemon, all agents completing).

**Reliability findings** (`docs/research/decoupled-memory-storage-architecture.md`, section 14): the agents that did not
finish in the shared-profile RAM test failed on the provider's credentials (a shared rotating `auth.json`: 401 and
`PermissionError`), also without memd; ten processes attaching to one profile at once start exactly one daemon and all
succeed (no-LLM test, 5 rounds). Mutations at 10,000 records were rejected by the 200,000-character total cap as designed,
except that the cap also refused edits that did not grow the store; that is fixed (it now refuses growth only).

Commit hashes recorded in benchmark files map to published ones in `docs/research/commit-hash-mapping.md`.

**Rollback.** Frozen checkpoint: commit `cbf2fdd743` (tag `team-a-frozen-a59ebfd243`). To go back without changing code,
set `"decoupled_storage": false` (or delete the three storage keys) in `memd.json`: the daemon then behaves as the frozen
one (tested). Records already marked retrievable stay stored and searchable; list them with `memd_memory list`, or run
`memd/scripts/migrate_overflow.py --rollback <ledger>` for those the migration created. To restore the old binary as well,
check out `cbf2fdd743` and rebuild.

**Regression tests:** `memd/tests/test_decoupled_storage.py` (10) and `memd/tests/test_decoupled_regression.py` (23).
**Remaining limitations:** four histories; one model and one synthetic workload family; the standing policy is lexical
(it misses imperatives with no cue word, such as "Use tabs, not spaces", and treats cue words in temporary or technical
notes as durable); retrieval time grows linearly with record count (about 0.3 s per query at 10,000 records, about 1.4 s at 50,000); the error text for a total-cap rejection still quotes the standing limit.

## Final benchmark (original Hermes against this architecture)

Full report: `docs/research/memory-architecture-benchmark.md` (commit `137fcb10d2`; harness tag `final-benchmark-frozen`).
Synthetic, benchmark-inspired workloads, `gpt-6-luna` through `openai-codex`, 78 objectives per arm, 3 repetitions. **These are
not official benchmark scores.** Task designs are the development ones with new seeds, so this is not a fully held-out test.

| | Original Hermes `f42f579cf8` | Team A `ca37c98bcd` |
|---|---:|---:|
| Correct objectives | 137/234 (58.5%) | 180/234 (76.9%) |
| Total scored tokens | 55.95M | 54.65M |
| Tokens per success | 408k | 304k |
| Incorrect abstentions | 38 | 14 |

* Accuracy: statistical significance across the 16 task groups is **not** established at p < 0.05 (sign-flip p = 0.097; the six
  static histories alone give p = 0.031).
* Absolute token savings are **not** established: ingestion costs 15% more, and counting the tokens of interrupted runs turns
  -2.3% into +2.2%.
* **No RAM reduction.** With one profile per agent Team A uses 23-39% more; with a shared profile it is about equal.

## Known limitations

* Test-time procedural learning tied original Hermes (8/18 each); exhaustive "list every item" questions fail in both arms.
* The standing/retrievable policy is lexical; retrieval time grows linearly with record count.
* int8 embeddings need the manual model step (section 6); `hermes memory setup` installs the 32-bit model and does not keep the
  storage keys of `memd.json`.
* The daemon builds with a C toolchain; see `memd/README.md`.

## Rollback

| To get back | Do |
|---|---|
| Original Hermes behaviour | `memory.provider: ''`, `learning.provider: none` (both are the shipped defaults) |
| No procedural learning | `learning.provider: none` |
| The pre-tier memory architecture | `"decoupled_storage": false` in `memd.json` (tag `team-a-frozen-a59ebfd243`) |
| Fork-based reviews | `memory.review_request: full` |
| `main` before this integration | tags `backup/main-origin-pre-team-a`, `backup/main-local-pre-team-a` |

## 1. Retained architecture

```text
user message ──► prefetch: matching memories attached to the message (once per conversation)
      │
main model      system prompt: frozen startup list of durable facts; one memory tool (memd_memory)
      │         when the list is complete. Told not to save on ordinary turns.
      ▼
every 5 user messages and at session end ──► durable review queue (review_queue.sqlite3)
      │
one model call: new messages + related stored memories ──► insert / update / enrich / skip / conflict
      │
deterministic checks (schema, known ID, source message, content pin, duplicate, threat scan, limits, approval)
      ▼
Rust daemon (memd), one per profile, shared by its agents: SQLite + sqlite-vec + FTS5, int8 embeddings
```

| Component | Where | Switched on by |
|---|---|---|
| Shared Rust daemon, persistent SQLite | `memd/crates`, `memd/clients/python/hermes_bridge.py` | `memory.provider: hermes-memd` |
| INT8 embeddings | `profile_reembed.py`, `memcore/src/reembed.rs` | install step (section 6) |
| Adaptive hybrid retrieval | `memcore/src/sqlite.rs` | always on |
| Startup list selected in the daemon | `memcore/src/snapshot.rs`, `initial_context.py`, `agent/compact_initial_context.py` | `memory.compact_initial_context.enabled` |
| One memory tool (`memd_memory`) | same | `compact_initial_context.single_tool_when_complete`, `single_tool: memd_memory` |
| Deterministic prefetch, no repeats | `task_prefetch.py` | `"task_prefetch": true` in `memd.json` |
| Mid-session updates to the frozen list | `initial_context.py` (`updates_since`) | with the startup list |
| Background-only saving, batch of 5 | `agent/review_selector.py`, `turn_context.py`, `turn_finalizer.py` | `save_mode: background`, `selective_review: true`, `nudge_interval: 5` |
| Single-call LLM reconciliation, correction history | `agent/review_reconcile.py`, `native_store.py` | `review_reconcile: llm` |
| Durable queue, session-end extraction | `agent/review_jobs.py`, `review_scheduler.py`, `review_context.py` | `selective_review: true` |
| Semantic and episodic memory, separate capacity | `native_store.py` | always on; `episodic_char_limit` in `memd.json` |
| Atomic operations and receipts | `memcore/src/native.rs` | always on |
| Extraction of `Decision:`-style lines before compaction | `agent/compaction_memory_extraction.py` | on with the startup list (`extract_on_compaction`) |

Procedural learning (`learning.provider: prime` with trajectory learning) is part of this configuration, as benchmarked. Hermes itself
still ships it off.

## 2. Configuration

`memd/optimized/config.yaml` (merge into the profile's `config.yaml`) and `memd/optimized/memd.json`:

```yaml
memory:
  provider: hermes-memd
  save_mode: background
  selective_review: true
  nudge_interval: 5
  review_reconcile: llm
  review_stop: single
  review_request: lean
  background_save_guard: capacity
  memory_char_limit: 2200
  user_char_limit: 1375
  compact_initial_context:
    enabled: true
    single_tool_when_complete: true
    single_tool: memd_memory
    token_budget: 1500
learning:
  provider: prime
  prime: {enabled: true, scope: global, trajectory: {enabled: true}}
```

```json
{ "task_prefetch": true, "search_note_asks_only": true, "decoupled_storage": true,
  "semantic_storage_chars": 200000, "user_storage_chars": 100000, "episodic_char_limit": 100000 }
```

`memory.write_approval` is not set by it: your approval setting stays.

**Alternatives kept for comparison and rollback:** `review_reconcile: heuristic` (word and distance checks);
`review_stop: reply | batch`; `save_mode: model`; `compact_initial_context.enabled: false`; `memory.provider: ''`
(original file memory). Original Hermes itself is upstream `f42f579cf8`.

**Combination rules** (enforced in code since the consolidation, tested in `memd/tests/test_optimized_config.py`):
the one-tool surface applies to background or selective saving only when `review_reconcile: llm`, because heuristic
reviews write with the `memory` tool. With `save_mode: model` and `selective_review: false`, `single_tool:
memd_memory` still removes the periodic review, as before.

### Differences from original Hermes

| | Original Hermes | This configuration |
|---|---|---|
| Storage | `MEMORY.md`, `USER.md` | daemon database; capacity limits still apply to durable facts |
| Who saves | the model, plus a review every 10 turns | the review; the model only on request (an instruction, not enforced) |
| Unattended correction | `replace` is staged for approval | applied, earlier text kept in `metadata.history` |
| `write_approval: true` | everything asks or is staged | the same, including `memd_memory` remember and compaction extraction |
| Past events | in the notes file, in the prompt | kept apart, reached by prefetch or recall |
| Memory in the prompt | two blocks | frozen list plus per-message updates and matches |
| Memory tools | `memory` | `memd_memory` (both when the list is incomplete) |

A memory approved after staging from `memd_memory` or compaction keeps its text but not category, tags or importance.

## 3. Commits and changed files

All on branch `memd/single-memd-tool`, local only. Full list: `git log --oneline f42f579cf8..HEAD`; files:
`git diff --stat f42f579cf8..HEAD`.

| Work | Commits |
|---|---|
| Memory engine and persistence | `8a1104d0ec` `16f67e2c96` `8a05d6c609` `23b096a947` |
| Hermes integration, durable review jobs, subagent access | `a98447a003` `3029d94a8c` `78c7698ff2` `76f29c4bfe` `5a4880a14d` |
| Startup snapshot and context | `63218af3a9` `a5d827f889` `4faa44ffba` `a786790580` `7a4e5909b4` `fa0a10845f` |
| One memory tool, daemon-side edits | `ad3e651b01` `fe7608ef69` `3d17b7a023` `a1b917a3b6` `a118f393b6` `55bd6a69e7` `2cc1def6a8` |
| Prefetch, re-embedding, event capacity, adaptive ranking | `70495d3f55` `66c613c6cd` `ffb2a65280` |
| Write checks, selective and background saving | `157d7857cc` `58eb959e53` `95dfeb585a` `a5c2ba9ef0` `9cda112921` `46e70c1122` `da21bd624d` `056edbddfd` `61a4d09483` |
| LLM reconciliation | `845f7313c4`; harness `529dbd7b83`; report `011782844e` |
| Consolidation | the commit that adds this section |

The consolidation changed: `memd/optimized/` (new), `agent/compact_initial_context.py`, `review_context.py`,
`turn_context.py`, `prompt_builder.py`, `system_prompt.py`, `compaction_memory_extraction.py`, `run_agent.py`,
`memd/clients/python/hermes_bridge.py`, tests, `benchmarks/remaining_experiments/smoke_optimized.py` and docs.

**Conflicts found and fixed when the features were first combined:**
1. With the one-tool surface, periodic and session-end extraction never ran.
2. The one tool's description told the model to save what the review saves.
3. `memd_memory` remember and compaction extraction saved without asking when `write_approval` was on.
4. (Not a combination issue) session-end review broke a context-engine test.

## 4. Benchmark results and limitations

Full tables: `benchmarks/remaining_experiments/REPORT.md`. **No benchmark has measured the consolidated
configuration as a whole**: the comparison below ran without the startup list, one tool, prefetch or int8.

| 24 runs per arm, GPT-6 Luna (section 34) | Original | Heuristic, one call | LLM reconciliation |
|---|---|---|---|
| Facts recalled, hand-checked (of 234) | 209 | 219 | 233 |
| Corrections, hand-checked (of 30) | 24 | 25 | 30 |
| Outdated values left | 5 | 5 | 0 |
| Precision | 0.94 | 0.92 | 0.95 |
| Total tokens against original | | -16% | -18% |
| Fresh-session answers right | 128/146 | 125/147 | 128/145 |

| Separate measurements | Result | Section |
|---|---|---|
| int8 daemon memory | 51 MB against 116 MB committed | 19 |
| int8 retrieval | 31 against 33 of 34 reworded questions in the top 10 | 8 |
| Startup list at 10,000 records | 109-132 ms against 661-888 ms | 11 |
| List + prefetch tokens | 39% below model-driven search on new questions; level with original-style memory when cached input is weighted | 12, 18 |
| Shared daemon RAM against original Hermes | more below about 20 agents, equal at 20 | 23 |

Limitations: one model; small stores in the live tests; two repetitions; pattern scoring; conversations written by the
implementer; in sections 33-34 the original-Hermes arm saved with upstream code but its fresh-session questions ran
this fork over its files; dollar costs are assumed weights.

**Smoke test of the consolidated configuration** (`smoke_optimized.py`, int8, 8 December): the complete run showed
the startup list with one tool, a periodic and a session-end review of one call each, both corrections applied, the
event stored as an event, the undecided idea not stored, correct answers in two fresh sessions without a tool call,
and prefetch attaching memory. Failed: the main model made one `replace` and one `remember` itself, so that
correction has no history. A later repeat stopped halfway on the provider's usage limit.

A full repeat on 9 December used the **32-bit model** (the int8 model folder used before was no longer on disk).
Everything else passed again except that the main model made both corrections itself with `replace`, so no history was
kept and the "review correction keeps history" check failed.

A further repeat the same day on int8 (downloaded again, checksum matching section 8's) passed **every check**: the
main model saved nothing itself and the review's correction kept history. Whether the main model saves on its own
therefore varies between runs: it did in two of the three complete runs.

**Tests** (8 December, Windows): 90 memory, review, prompt and approval test files plus the 41 Rust tests. Failing,
and failing without the consolidation too: `test_write_checks.py::
test_repeat_correction_conflict_and_event_are_told_apart`, `test_memory_tool.py::...test_deduplication_on_load`, and
8 in `test_in_place_compaction.py` (Windows file lock; also on upstream).
`test_background_review_toolset_restriction.py` failed once under load and passed on repeats. Tests were run with
pytest directly because the checkout's `.venv` is stale.

## 5. Known unresolved issues

- The main model sometimes saves or edits despite background-only saving; such edits keep no history and can bundle
  several facts.
- Reconciliation replaced a lasting habit with a temporary change, and updates a bundled record without splitting it.
- Fresh sessions sometimes fail to answer from a stored fact (17 of 145 in section 34): retrieval was not changed.
- An explicit `/refine` review in a one-tool session has no `memory` tool to write with (read from the code, not
  tested).
- Candidate selection for reconciliation is untested with a real model on large stores (offline: 18-20 of 20).
- Startup still reads every record at large sizes.
- int8 needs a manually obtained model; setup installs the 32-bit one.
- The installed plugin is a copy: update it after pulling changes (section 6).
- `write_checks` fails one of its own tests (see above); it affects the heuristic mode and `memd_memory` remember.

## 6. Running the optimized architecture

From the checkout, with Hermes and `hermes-memd` stopped:

1. Install or update the plugin copy: copy `memd/clients/python/*.py` and `plugin.yaml` into
   `<HERMES_HOME>/plugins/hermes-memd/`.
2. `hermes memory setup`, choose `hermes-memd`. It builds the daemon and installs the 32-bit model.
3. Merge `memd/optimized/config.yaml` into `<HERMES_HOME>/config.yaml`.
4. Merge the keys of `memd/optimized/memd.json` into `<HERMES_HOME>/memd.json` (prefetch, search note, decoupled storage and its budgets;
   set `"decoupled_storage": false` to roll back). Do this again after re-running `hermes memory setup`, which does not keep the storage keys.
5. For int8 embeddings, put `model.onnx` (the `model_int8` variant of `Xenova/all-MiniLM-L6-v2`, SHA-256
   `afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1`) and its tokenizer files in one folder, then:

   ```powershell
   hermes memd reembed --model-dir C:\path\to\int8
   ```

   ```powershell
   hermes memd reembed --model-dir C:\path\to\int8 --apply
   ```

   The first command previews. The old database is kept; running it again with the previous model folder goes back.
6. Start Hermes. A new session picks the settings up; a resumed one keeps the tools it started with.

Check it on a throwaway profile (uses real model calls):

```powershell
cd benchmarks\remaining_experiments
```

```powershell
$env:EXTRACT_WORKER='extraction_trace_worker.py'; python smoke_optimized.py C:\path\to\int8
```

## Stage history

## Native extraction integration

The native Hermes background reviewer now persists through the selected Rust
provider's native-store adapter. See [audit, migration and validation](memd/NATIVE_REVIEW.md).
The native `memory` tool, explicit `memd_memory` remember, approvals, Journey and
reset consumers share Rust-backed records. USER and MEMORY use distinct
profile-derived namespaces. No additional extractor, timer, model or learning
step is introduced. Context formation remains separate. This supersedes the
older "future extraction" statements in the stage history below.

## Finalized architecture

Team A extends Hermes at the memory boundary. It does **not** replace the agent
loop or acquire ownership of raw conversation history. Team B's AVO-inspired
provider remains independent and unchanged.

```text
Hermes conversation / original session persistence (Hermes owns this)
       |
       | explicit memory or native Hermes background review
       v
Already-extracted semantic / episodic record + source reference
       |  Python MemdClient / versioned JSON Lines v1
       v
Rust memd runtime (Unix socket; current-user Windows named pipe; development TCP)
       |
       v
memcore::SqliteStore <--- EmbeddingBackend (offline FastEmbed or explicit synthetic fixture)
       |
       +--- SQLite: records, metadata, scopes, provenance, migrations
       +--- sqlite-vec: normalized float32 embeddings, cosine distance
       +--- FTS5: keyword candidates / BM25
       |
       v
Scoped vector / keyword / hybrid retrieval -> ranked records + provenance
       |
       v
A2 ContextBuilder -> temporary, token-budgeted context package -> Hermes caller

A2 Prime-inspired API -> callback task harness + separately validated/versioned artifacts
Team B AVO-inspired provider -> independent learning implementation
```

SQLite with sqlite-vec is the selected persistent memory backend. There is no
external vector database or cloud requirement. sqlite-vec stores/searches vectors;
the embedding provider generates them. Performance must be benchmarked at the
target dimension, model, data size and concurrency before scalability claims.

## Data categories, owners and lifecycles

| Category | Owner / storage | Lifecycle |
|---|---|---|
| Raw sessions and messages | Existing Hermes persistence | Existing Hermes policy, format and locations, unchanged |
| Semantic memories | A1 / separate SQLite database | Explicit ingest, update, expiry filtering, delete |
| Episodic memories | A1 / same memory database | Extracted task/error/solution/outcome, same lifecycle |
| Memory embeddings | A1 / sqlite-vec virtual table | Atomic insert/replace/delete with memory |
| Metadata and provenance | A1 / memory rows | Persisted with memory; references only |
| Validated Prime learning artifacts | A2 / separate versioned artifact store | Proposal, validation, promotion, rollback; not memory facts |
| Context packages | A2 / generated on demand | Temporary, token-budgeted, not transcript or learning storage |
| AVO learning | Team B / its existing implementation | Independent; untouched by this task |

### Original session storage is strictly preserved

Inspection found that this fork **already uses SQLite for original transcripts**:
`hermes_state.py` resolves profile-aware `get_hermes_home()/state.db`;
`hermes_state_messages.py` persists session/message records;
`agent/session_persistence.py` owns agent transcript flushing and trajectory export.
`hermes_state.py::divert_session_transcript_jsonl` also supports the existing
`sessions/<session_id>.jsonl` recovery path. None of those paths or formats changes.
The new SQLite database is a **different file** containing extracted memories only.
No transcript migration, duplication, relocation, deletion or new transcript writer
is implemented.

Hermes already provides stable session IDs and `messages.message_uid`.
`agent/message_metadata.py::MESSAGE_UID` documents that logical UID as preserved
across restarts, compaction copies, rotations and rewrites. Physical message row IDs
can change and should not be the preferred reference.

Recommended opaque provenance format (URI components must be percent-encoded):

```text
hermes://<profile-identity>/sessions/<session-id>/messages/<message_uid>
```

The extractor/caller supplies `session_id` and `source_ref`; memcore never opens,
validates, resolves or copies the referenced transcript. Preserve a profile identity
because different Hermes profiles are isolated islands. For legacy exports lacking
UIDs, a caller may reference a transcript locator + SHA-256 of an immutable snapshot
+ message ordinal (optionally a message-content digest). This identifies a version
and occurrence; content hashes alone cannot distinguish repeated messages. Such a
legacy snapshot resolver remains planned. The optional Python bridge implements
read-only session/message source lookup using current durable UIDs, including
copies/rotations, without changing the original transcript storage.

Do not configure `--store` to point at Hermes `state.db`, any transcript, Prime
artifact, or an existing JSONL memory file. Legacy JSONL support remains available
as a library API; automatic import/migration is deliberately absent. Back up and
explicitly export/import extracted records if a later migration is required.

## Implemented storage schema

`memcore::MemoryRecord` flattens the existing `MemoryEntry`, preserving its
`content`, `category`, `tags`, string metadata, ID and UTC timestamps. It adds
`namespace`, `agent_id`, `session_id`, `kind` (`semantic`/`episodic`), `source_ref`,
`importance`, `confidence`, `access_scope` and optional RFC3339 `expires_at`.
This preserves the completed entry/category API rather than renaming `content` to
`text`; the daemon continues accepting the existing `text` alias. Importance and
confidence are optional finite values in [0,1]. Existing categories are independent
of the broader semantic/episodic kind. Prime artifacts are not a memory kind.

| Table/index | Purpose / relationship |
|---|---|
| `embedding_space` | Singleton model identity (including caller-declared revision/configuration) and dimension for the whole DB |
| `memories` | Integer internal row ID, unique public string ID, indexed scope fields, normalized text, content/tags, expiry epoch, JSON payload with typed metadata |
| `memory_vectors` | `vec0` normalized float32 vectors keyed by the same internal row ID, configured dimension and cosine distance |
| `memories_fts` | External-content FTS5 index of content and tags, same row ID |
| `memories_scope`, `memories_session` | Scope/kind and session indexes |
| unique dedup index | `(namespace, access_scope, agent_id, kind, normalized_text)` |

Migration 001 creates records, identity, indexes and FTS synchronization triggers.
Migration 002 creates dimension-specific vec0 and the vector delete trigger.
`PRAGMA user_version` tracks the schema; migrations run within one immediate
transaction. Future schema versions are rejected. Vector virtual tables cannot
carry an ordinary foreign key: API transactions and a memory-delete trigger keep
the shared row-ID relationship consistent. Direct external database mutation is
unsupported. Model/dimension mismatch fails at open/insert/query, never silently
mixes spaces. Changing the space requires a separate DB or future explicit re-embed.

Exact duplicate detection lowercases and collapses whitespace **only**, within
the same namespace, access scope, agent and kind. It returns the existing ID without
merging metadata/provenance. An update colliding with another ID fails. It does not
merge semantically similar or contradictory facts. Expired rows remain stored and
are filtered during retrieval; explicit update/delete controls their lifecycle.

## Ingestion, embeddings and retrieval

`SqliteStore::ingest` accepts an already-extracted `MemoryRecord` and an
`EmbeddingBackend`; `store` also accepts a validated `Embedding` supplied by the
caller. IDs may be generated with `MemoryEntry::new` or explicitly supplied.
Invalid records/embeddings fail before committing. `update` replaces an existing
record and re-embeds it; `store` is the compatibility upsert. Creation time survives
updates. Every upsert currently regenerates the embedding, including metadata-only
updates. Embedding failure leaves the previous committed state intact.

The existing offline FastEmbed provider loads provisioned ONNX/tokenizer files;
no new heavyweight model runtime was added. Production daemon configuration uses
`--model-dir`, an explicit `--ort-dylib` library, and `--model-revision` (default `model-v1`, the existing provisioning
release). The persisted identity includes revision, mean pooling, no prefix and L2
normalization. Operators must change the revision when replacing artifacts; it is
not an automatic cryptographic artifact verifier. Custom providers must encode
weights/version, tokenization, pooling and role-prefix configuration in `model_id`.
Vectors are validated and L2-normalized by the existing `Embedding` API.

`SyntheticEmbedding` is deterministic FNV-1a token hashing with a configurable
dimension. `--synthetic` explicitly enables it without a model or API key. It is
only a test/benchmark fixture and **does not provide production semantic quality**.
There is no implicit fallback from a failed production model to synthetic vectors.

The follow-up fixed Windows loading its old system ONNX DLL instead of the supplied
library. Runtime initialization now uses a canonical explicit path and disables
telemetry; incompatible libraries fail cleanly. Both real-model Rust tests pass.
Full setup and current verification are in [INTEGRATION.md](memd/INTEGRATION.md).

Retrieval pipeline:

1. Validate request and cap top-k (100 at the protocol boundary).
2. For vector/hybrid queries, generate one query embedding in the same space.
3. Restrict namespace, access scope, exact agent ownership, optional session/kind/tag
   and expiry **before** vector candidate selection; use vec0 KNN cosine distance.
4. Keyword retrieval quotes user terms, uses FTS5/BM25, and applies the same filters.
5. Hybrid retrieval combines at most k candidates from each branch using reciprocal
   rank fusion: `sum(1/(rrf_constant + rank))`, rank starting at 1, default constant 60.
6. Sort deterministically by score then internal row ID, return at most k full records,
   score, optional vector distance and provenance. Both hybrid branches share a snapshot.

Legacy `retrieve(query,k)` retains its vector/cosine score contract and 0.3 threshold
in the default namespace/private/unowned scope. Explicit `scope` or `mode` selects
the new retrieval interface without the legacy threshold. Scope defaults are
`namespace=default`, `access_scope=private`, `agent_id=None`; missing agent means
unowned records only, not all agents. Callers choose a shared namespace/access scope
and omit agent ownership to share records deliberately. These are query boundaries,
not authenticated per-user authorization; local transport access must be trusted.

`search_sessions` remains the existing empty session-history hook; it **does not**
search memory facts. Real Hermes session-history lookup remains planned.
`maybe_extract` remains an empty hook, not an automatic extraction pipeline. The
opt-in Python provider has separate read-only original-session history/source
operations; the daemon hook retains its compatibility behavior.

### Example already-extracted inputs

```json
{"v":1,"id":"s1","op":"store","entry":{"content":"User prefers concise Rust examples","kind":"semantic","category":"preference","namespace":"project-a","access_scope":"team","agent_id":"assistant-a","session_id":"session-42","source_ref":"hermes://profile-a/sessions/session-42/messages/uid-7","importance":0.8,"confidence":0.95,"tags":["rust","preferences"]}}
{"v":1,"id":"s2","op":"store","entry":{"content":"Cargo build failed because link.exe was absent; a GNU toolchain enabled the storage tests","kind":"episodic","namespace":"project-a","access_scope":"team","agent_id":"assistant-a","tags":["build","solution"]}}
{"v":1,"id":"r1","op":"retrieve","query":"Rust build solution","k":5,"mode":"hybrid","scope":{"namespace":"project-a","access_scope":"team","agent_id":"assistant-a"}}
```

This accepts memories someone has already selected/extracted. It does not read
every turn, embed every message, invoke an LLM extractor, or claim autonomous learning.
Automatic extraction uses only Hermes' existing review cadence and prompts.
Integration must preserve
Hermes's cached prompt prefix and role alternation; do not rebuild system prompts
mid-conversation or inject synthetic user messages.

## RAM and concurrency strategy

Startup opens SQLite and applies migrations; it never loads the memory corpus or
all embeddings into Rust collections. One mutex-protected connection serializes
DB operations per engine; embedding generation happens before acquiring that lock.
SQLite WAL plus a configurable busy timeout coordinates separate connections/processes.
Writes use immediate transactions and `synchronous=FULL`; hybrid reads use a single
snapshot. WAL does not make this one connection execute parallel reads.

Defaults: 4 MiB SQLite page cache, mmap disabled, temp storage on disk, max top-k 100,
busy timeout 5000 ms. CLI flags: `--cache-kib`, `--max-top-k`, `--busy-timeout-ms`,
`--rrf-constant`. Rust callers use `SqliteConfig`. Returned candidates occupy O(k)
application memory (hybrid at most 2k), plus records/one query vector. SQLite/vec0
still scans vectors and may allocate internal candidate/filter state; cache size
is **not** a hard RSS cap. The local model's runtime/weights add memory separately.
The existing per-client thread transport remains; very high connection counts need
their own resource/throughput evaluation before deployment.

## Repository layout and team ownership

```text
TEAM_A_README.md
memd/
  Cargo.toml, Cargo.lock              existing Rust workspace
  crates/memcore/src/
    types.rs, embedding.rs           existing entry/model interfaces (preserved)
    storage.rs                       existing JSONL and in-memory APIs (preserved)
    sqlite.rs                        persistent typed memory/retrieval engine
    migrations/001.sql               initial relational + FTS schema
  crates/memcore/tests/sqlite_storage.rs
  crates/memd/src/lib.rs, main.rs     existing IPC + SQLite runtime adapter
  clients/python/memory_client.py    backward-compatible v1 client extensions
  clients/python/context_builder.py existing Python selection and packaging with optional detail budgets, rank-aware utility cutoff, and explicit supersession handling
  clients/python/prime_learning.py  versioned procedural artifact store and evaluator
  clients/python/task_harness.py   provider-neutral callback execution + experience capture
  tests/test_persistent_client.py    real-daemon Python/client/transport tests
  scripts/measure.py                existing IPC/RSS tool, preserved
  scripts/benchmark_storage.py      synthetic storage/latency/RSS benchmark
  protocol.md, README.md
```

**A1 owns** SQLite storage/migrations, embeddings, indexing, scoped retrieval,
memory ingestion, provenance and storage benchmarks. **A2 owns** daemon runtime,
context formation, Prime learning artifacts and Hermes integration. Their shared
boundary is structured memory and ranked records over versioned JSON Lines, not
a dependency on an agent loop. Team B owns AVO independently. A1 can run Rust tests
with no Hermes, Prime, context builder or AVO provider.

## Roadmap and evidence status

| Stage | Status / remaining deliverable |
|---|---|
| Weeks 1–2 foundations | Existing workspace, entry types, normalized embeddings, offline model loader, JSONL storage, IPC, mock backend, Python client and measurement tools preserved |
| Persistent-storage stage | Implemented: SQLite migrations, semantic/episodic ingestion, vec0, FTS5, hybrid ranking, metadata/scope/expiry filtering, updates/deletes, dedup, source lookup, persistence |
| Storage verification | Passing standalone deterministic Rust tests and real-daemon Python tests; see validation/benchmark receipt in `memd/VALIDATION.md` |
| Context formation | Existing A2 builder reused by the opt-in MemoryProvider; real plugin discovery and MemoryManager tool-result dispatch pass integration tests without prompt mutation |
| Prime learning | Deterministic experience/artifact store and callback harness implemented; Hermes config, automatic turn capture, real reviewer/evaluator execution, and prompt activation remain incomplete; see `PRIME_LEARNING.md` |
| Hermes extraction/integration | Opt-in native background review through Rust persistence; native cadence, full same-model history and existing routed digest preserved; explicit remember/recall/source/history share storage |
| Production/platform proof | Windows GNU tests pass; real ONNX inference and named pipes/current-user ACL implemented and tested; native MSVC and Unix validation still require their respective hosts |
| Evaluation stage | Synthetic capacity/latency/RSS tooling implemented; real semantic-quality evaluation and larger/production-platform scale claims remain planned |

## Evaluation design

Explicit recall uses provider-reported occupancy from the prior request and the
cached active model context limit. A send-boundary check includes tool schemas and
can trim the memory tool result in the API copy; Hermes' own prompt-pressure and
compaction path stays authoritative. Since the provider does not expose its active
tokenizer here, this path uses the shared Hermes rough counter plus safety padding.
The ContextBuilder accepts a caller-supplied counter and applies it to the final
serialized context, not just raw memory text.

Rust schema migration 003 persists optional, same-scope `superseded_by` links.
Current retrieval excludes marked-old rows by default; explicit historical recall
returns them with the replacement ID and provenance. Cycles, self-links, missing
targets and cross-scope links are rejected transactionally. No semantic freshness
or contradiction detector runs.

Keep correctness and semantic quality separate. Tests use temporary databases,
deterministic synthetic vectors, real imports and real SQLite/vec0. They cover
initialization/migration, both memory kinds, metadata, dimension/model validation,
vector/keyword/hybrid retrieval, atomic update/delete, duplicate handling, ownership
isolation, restart persistence, concurrent operations, protocol/Python compatibility
and byte-preserved original-transcript fixtures. No Hermes persistence code is edited.

`benchmark_storage.py` runs 1k/10k/100k synthetic records by default, records insertion
median/p95, three restart/warm retrieval trials, vector/keyword/hybrid median/p95,
concurrent hybrid throughput/latency, sampled RSS, main/WAL/SHM file sizes and vec0
allocated pages versus raw float32 bytes. Outputs have unique run directories and
are never deleted or overwritten. Restarts retain OS cache: they are process-cold,
**not** disk-cold. Synthetic vectors establish costs, not semantic recall/accuracy.
Use the same machine/build/dimension/settings for comparisons; report model RSS
and inference costs separately. Real quality requires a labeled semantic/episodic
query set with the production model, recall@k/MRR, conflicting-fact checks and
task-outcome/token-cost comparisons. Do not report these as measured until run.

The latest ContextBuilder packaging-only comparison is recorded in
[memd/INTEGRATION.md](memd/INTEGRATION.md#live-context-budget-and-historical-retrieval):
the smaller synthetic ceiling saved 30.5% memory tokens but retained 4/10 versus
5/10 manually labeled required records. The utility cutoff produced no additional
token reduction, so it stays disabled by default. This does not establish query
quality or task outcomes.

The 1k/10k/100k synthetic runs have completed; [validation receipt](memd/VALIDATION.md)
records their actual measurements and shared-machine limitations. At 100k, the main
DB was 156.8 MB and peak sampled RSS 18.0 MB, while hybrid latency/concurrency still
show a need for performance work. These results do not establish semantic accuracy.

The follow-up also evaluates actual MiniLM embeddings on a 10-memory/9-query labeled
smoke set: vector recall@3/MRR@3 = 1.000/1.000; hybrid = 1.000/0.926. Real-model peak
sampled RSS is about 228 MB, including weights/inference. A fresh-copy x64 100k
synthetic retrieval repeat peaks near 17 MB RSS but shows about 865 ms hybrid median
and 1.06–1.16 concurrent hybrid RPC/s. These small/shared-machine evaluations expose
limitations rather than certify production quality or scale; full raw receipts are
in [VALIDATION.md](memd/VALIDATION.md).

## Decisions remaining, risks and safeguards

SQLite/sqlite-vec, transcript ownership, independent providers and A1/A2 ownership
are finalized. Remaining decisions: production embedding artifact/revision and
hardware budget; real retrieval-quality thresholds beyond the small labeled smoke
set; artifact promotion policy; per-agent authentication; whether
measured contention warrants a bounded read pool. No custom vector index or allocator.

Risks: brute-force vector cost, model-space drift if operators reuse revisions,
source disappearance under original retention policies, bounded-query but unbounded
client counts, WAL growth under long readers and prototype integration gaps. Safeguards:
identity checks, immutable revision discipline, transactions, conservative dedup,
exact ownership filters, provenance-only storage, explicit expiry, preserved mock/
legacy APIs, read-only original-source access and measurement before scaling claims.

## Final deliverables

The deliverable is an independently testable persistent memory engine and its daemon
adapter, backward-compatible client/protocol, migration and correctness tests,
synthetic/real-model evaluation tooling, secure Windows named pipes, an opt-in
Hermes provider and evidence-based documentation. A complete Prime algorithm,
Team B changes, transcript migration and representative
production semantic-quality certification remain outside this delivery.

## Trajectory-based procedural learning (redesign of the Prime-inspired learning)

Opt-in (`learning.prime.trajectory.enabled`, default false). Experiences are references into the session database
(no copied transcripts); a durable job scheduler (periodic N=10 experimental, session end, structural events, manual)
runs a single-call background evaluator that may return nothing; structured operations (INSERT, UPDATE, ENRICH, SKIP,
CONFLICT, SUPERSEDE) are applied to individually versioned procedures with selective validation levels 1 to 4; relevant
procedures are retrieved deterministically per message under a token budget. Frozen memory checkpoint `f12d56f745` and the
Rust engine are unchanged. Procedural records live in `<HERMES_HOME>/learning/learning.db` (SQLite), not in memd.

Status: 42 new tests pass; a small real-model pilot (GPT-6 Luna) gave 13/13 on a development set that was tuned on
itself, 7/8 on a held-out set, and partial transfer (4/9 vs 0/9) of one narrow learned procedure to different executable
tasks. **Not demonstrated**: autonomous learning in a live Hermes agent, and the arm A to D comparison.
Activation policy revised (structured, deterministically checked evidence; user-corrected, objectively verified procedures can
be Level-2 active; observed discoveries from successful trajectories; no extra LLM call). Fresh 3-replicate live A/B/C pilot
(held-out 7/8/10 of 18, no significance claim; one clear attributable effect on the SQLite task; retrieval over-matches on
generic words): `docs/research/trajectory-learning.md` section 16. Full design,
schemas, triggers, validation policy, limitations and rollback: `docs/research/trajectory-learning.md`; audit of sources
and storage: `docs/research/trajectory-learning-audit.md`.
