# Running the completed local memory integration

Native Hermes background memory review is now supported through the same selected
provider. Read [NATIVE_REVIEW.md](NATIVE_REVIEW.md) before switching an existing
profile: it documents exact review behavior, explicit import/export and rollback.
There is no automatic Markdown import, dual-write, or custom extraction trigger.
Rebuild the daemon and update the installed plugin together: the adapter requires
the backward-compatible v1 `inventory`, `native_edit` and `compare_exchange`
additions. The plugin checks what the daemon advertises in `ping` and refuses an
older one with `incompatible_daemon`: rebuild with `hermes memory setup`, stop the
running memd process and start Hermes again.

## Explicit ONNX Runtime loading

The previous failure was a **DLL search-order bug**: the supplied workspace DLL
really is ONNX Runtime 1.31.1 and supports API 24. Windows selected its older
System32 runtime (1.17.1) when executables imported the generic DLL name. Merely
adding the correct directory to PATH did not fix that search order.

FastEmbed now uses `ort-load-dynamic` and the existing `ort` dependency is declared
directly to initialize an explicitly selected, canonical library path. It checks
runtime compatibility before session initialization and disables telemetry. One
library/environment is shared per process; changing its path requires a restart.
There is no automatic binary download during builds. Missing/incompatible libraries
return errors, with no synthetic fallback and no system DLL replacement.

Use `--ort-dylib PATH` on the daemon. Library users can call
`FastEmbedBackend::load_with_runtime(model_dir, config, library_path)`;
`load_from_dir` uses existing `ORT_DYLIB_PATH`, or a library inside the model directory.
Use an architecture-matched library (`onnxruntime.dll`, `libonnxruntime.so`, or
`libonnxruntime.dylib`) providing API >=24. Model revision/configuration remains a
separate embedding-space identity. Inference uses two intra-op threads to bound CPU
usage; weights/runtime still dominate real-model RSS.

On this workspace's Windows setup:

```powershell
# Uses the existing local x64 GNU compiler/toolchain and actual workspace DLL.
./memd/scripts/windows.ps1 -Action test
./memd/scripts/windows.ps1 -Action build -Release

./memd/scripts/windows.ps1 -Action run -Release -DaemonArgs @(
  '--pipe', 'hermes-memd',
  '--store', 'memd/data/real-memories.db',
  '--model-dir', 'memd/models/all-MiniLM-L6-v2',
  '--model-revision', 'model-v1'
)
```

The helper temporarily sets process-local compiler/runtime variables and restores
them afterward. Override `-RuntimeLibrary` / `-ToolchainBin` for another installation.
The general cross-platform invocation is:

```text
cargo run --manifest-path memd/Cargo.toml -p memd -- --socket "${TMPDIR:-/tmp}/hermes-memd.sock" --store /path/to/extracted.db --model-dir /path/to/model --ort-dylib /path/to/libonnxruntime.so
```

Always use a separate extracted-memory database, not Hermes `state.db` or artifacts.

## Windows named pipes

`--pipe NAME` serves the same v1 JSON Lines byte stream. The protected DACL grants
access to the current process user's SID only; remote clients are rejected. The
first-instance flag prevents an existing pipe from being silently taken over.
The server caps instances at 32 and waits for capacity. Connections use 8 KiB
buffers and preserve request IDs, structured errors and the 1 MiB request limit.

```python
from memd.clients.python.memory_client import MemdClient
with MemdClient(pipe_name="hermes-memd", timeout=5) as client:
    print(client.ping())
```

Python uses overlapped I/O with cancellation/deadlines, including timeout cleanup.
Unix sockets remain supported; loopback TCP remains useful for development and
measurement. No remote TCP interface is enabled.

## Opt-in Hermes plugin

`memd/clients/python/` is a self-contained directory plugin. Install **that directory's
contents** into `<active HERMES_HOME>/plugins/hermes-memd/` using your normal plugin
deployment workflow. It implements Hermes' existing `MemoryProvider` ABC and
`register(ctx)` contract; no files under core `plugins/memory/` or the agent loop
are changed. Keep the installed copy updated when changing this checkout.

Then, from the Hermes checkout, choose `hermes-memd` in `hermes memory setup`.
Setup builds the daemon from the checkout, installs the existing local model and
runtime into `<HERMES_HOME>/memd/`, and writes the default profile configuration.
The next Hermes session starts the daemon in the background. Later sessions need
only the usual Hermes launch; no manual endpoint entry or daemon terminal is needed.
Setup preserves an existing namespace, retrieval budget and explicit endpoint when
rerun. It copies runtime assets, never the memory database. Every location is derived
from the profile home at run time and is not saved: the database, daemon, model and
ONNX Runtime live under `<HERMES_HOME>/memd/`, the Windows pipe is
`hermes-memd-<profile hash>`, and the Unix socket is `<HERMES_HOME>/memd/memd.sock`.
Previously saved default endpoints and `daemon_path`, `model_dir`, `ort_dylib` and
`store_path` values are ignored as live locations. The first build
requires the local Rust toolchain; model/runtime assets come from the checkout and
are not downloaded.

Defaults in profile-local `memd.json` (non-secret configuration):

```json
{"namespace":"hermes","top_k":10,"token_budget":4000,"safe_available_tokens":1000,"detail_budgets":{"brief":300,"normal":1000,"deep":2000,"exhaustive":4000},"minimum_utility_per_token":0.0}
```

An optional `endpoint` overrides the derived one for manual or development daemons:
`pipe:NAME`, `unix:/absolute/path.sock` or development-only `tcp:127.0.0.1:7777`. The plugin still needs to be installed once before it can
appear in the provider picker. Activate it for the **next session** so the
prompt/toolset prefix remains stable.

Earlier versions could write one profile's records into another profile's database.
When a primary session starts (once per process), the profile reads its own records
from every live profile's `memd/memories.db` and from any old `store_path` (kept in
`memd.json` only for this), and copies them into its own database, one atomic
transaction for each of the memory and user scopes, then verifies the copy. The move
never changes or deletes a source file (see `hermes memd reclaim` below). `<HERMES_HOME>/memd/custody.json` lists the IDs
the profile has taken over, so a record deleted later is not copied again; do not
remove it. A record with the same text as one already held is not copied. A failure
is logged, never stops the session, and is retried by the next process. A large
scope is copied in the same single transaction, sent in parts; the daemon embeds each
copied record, so moving thousands of records delays that session start. Existing installs
must rerun `hermes memory setup` (and update the installed plugin copy): an older
daemon rejects some copies and rewrites `updated_at` on the others. Limit: a record
deleted before this ledger saw it can return from an old copy of the database, such
as one made by `hermes profile create --clone-all`.

### Standing memory and past events

The built-in memory limits (`memory_char_limit`, `user_char_limit`) and the memory block
in the system prompt cover semantic records only. Past events (`kind: episodic`) have
their own capacity, `episodic_char_limit` in `memd.json` (100,000 characters by default),
are never injected as standing memory, and are reached with `memd_memory` recall or the
experimental prefetch. A memory reset erases both, and a Markdown export writes both.
Replacing or removing an event works as for any entry, with write approval too: the change
is staged pinned to the whole entry, and looks among standing entries first, then events.
An edit that grows an event is held to `episodic_char_limit`.

### Checks on new memories

A memory saved with the memory tool is first compared with the most similar stored one of the same kind
(a daemon dry run, `write_checks` in `memd.json`, on by default; `memd_memory remember` is a deliberate
write and is not checked). The rule in `write_checks.py` (distance, word overlap, whether the values
differ, and whether the text is worded as a correction) then decides: a repeat is not stored again; a
correction ("we have now migrated from X to Y") replaces the entry it corrects, keeping the old text in
`metadata.previous_content`; a similar entry with a different value is stored and the reply carries a
warning; a dated incident ("the deploy failed yesterday") is recorded as an event instead of standing
memory. When the evidence is unclear the memory is simply added. Thresholds were chosen on hand-written
pairs (`benchmarks/remaining_experiments/similarity_eval.py`) for the bundled embedding model and need
re-tuning for another one.

With `task_prefetch`, a memory already in the session's live messages (in `state.db`) is not
attached again, also after a resume; after a compression it is attached once more, and the
attachment header says it is newer than any earlier memory text in the conversation.

### Changing the embedding model (`hermes memd reembed`)

`hermes memd reembed --model-dir DIR` previews and `--apply` moves this profile's records to the
model in `DIR` (`model.onnx` and its tokenizer files). Stop Hermes and this profile's memd first;
a database in use is refused. The daemon builds a re-embedded copy beside the current database
under an exclusive lock, writes `<HERMES_HOME>/memd/model.json` (the current model folder, its
revision and the database name), and retires the old database so it cannot be opened again.
Nothing is deleted. Never replace `model.onnx` by hand: vectors of two models would be mixed.
To go back, run the command again with the previous model folder, which keeps later writes.
Profiles with an explicit `endpoint` are refused. A different model needs its own prefetch cut-off.

### Removing the old copies (`hermes memd reclaim`)

Nothing is removed automatically. `hermes memd reclaim` previews, and
`hermes memd reclaim --apply` removes, copies of **other** profiles' records from the
**current** profile's database (`<HERMES_HOME>/memd/memories.db`; use `hermes -p NAME`
for another profile). It is available while `hermes-memd` is the active provider;
update the installed plugin copy first. The preview only reads files and prints record
counts and IDs, never contents.

A record is removed only when all of these hold; anything uncertain is kept:

- its owner is another live profile with a readable `memd.json`, no explicit
  `endpoint`, and a `memd/memories.db` that is a different file from this one;
- the record is in the owner's memory or user namespace (as its `memd.json` names
  them now), its ID is in the owner's `custody.json`, and the owner's database holds
  the same ID with an identical payload (every field including `superseded_by`;
  embeddings are not compared). The ledger alone is not enough;
- no record that stays in this database points to it through `superseded_by`.

`--apply` starts this profile's daemon if needed. Because the protocol does not name a
daemon's database, it first writes a throwaway record in a `reclaim-probe-…` namespace,
checks that it appears in this profile's file, and deletes it. It stops if it does not
appear. It then saves every listed record to
`<HERMES_HOME>/memd/reclaimed/<UTC time>.jsonl` (one payload per line) and synchronizes
the file; if that fails, nothing is removed. Deletion uses `compare_exchange`, rechecking
the owner each time, with at most three attempts per scope if this database changes. A
failure exits 1; scopes already reported as removed stay removed. A scope whose
exchange exceeds 64 MiB (some tens of thousands of records) cannot be reclaimed.

If an owner's database is later restored from an older backup, a removed record may
exist only in the saved file, and restoring it is manual. Those files hold memory
contents of other profiles and travel with backups or full clones of this profile.
Nothing deletes them; remove them yourself once you no longer need them for recovery.

The `memd_memory` provider tool supports:

- `remember`: ingest an already-selected fact/episode via structured `record`.
  Optional `target: user` stores persona/preferences; the default `memory` target
  stores environment/project facts. Matching native/explicit saves in the same
  target reuse the existing record ID. Native character budgets apply.
- `recall`: return a temporary budgeted context package as a tool result.
  Optional `detail` values are `brief`, `normal` (the default), `deep`, and
  `exhaustive`, with preferred budgets of 300, 1,000, 2,000, and 4,000 tokens.
  `detail_budgets` configures those values; `token_budget` is the hard cap and
  `safe_available_tokens` is the fallback ceiling. In the Hermes tool path, the
  bridge supplies cached prompt occupancy and context-window metadata when available;
  otherwise it conservatively falls back to 1,000 tokens. The Python builder accepts
  a caller-supplied counter and verifies the finished formatted package against its
  budget. Hermes does not expose an active provider tokenizer at this boundary, so
  the bridge uses Hermes' shared rough estimator with 25% padding and reports
  `hermes_rough_estimate_padded`; the builder uses the same estimator by default.
  Package diagnostics include the effective budget, selected IDs, provenance,
  retrieval/selection/omission/clipping counts, truncation, and an estimated
  candidate baseline/token-saved count; these fields stay outside LLM context text.
  Configure `minimum_utility_per_token` above zero to omit weak candidates and
  allow unused budget. Zero disables the cutoff. Hybrid retrieval uses RRF scores,
  which are treated as ranks rather than probabilities. Exact duplicate summaries
  are removed; explicit `superseded_by` metadata is honored. Expiry filtering occurs
  in Rust and timestamps alone do not discard historical facts. No semantic
  contradiction detector runs.
- `source`: resolve a returned `source_ref` against the current profile's original
  Hermes session DB, read-only, returning a bounded original excerpt.
- `history`: search original session messages read-only; never memory facts. It uses
  Hermes's ranked keyword search (any word order) over user and assistant messages and
  returns up to five short excerpts per page (`limit` up to 25). It skips this chat's live
  turns, undone turns and hidden helper sessions. The result carries `has_more` and a
  `next_cursor`; passing the cursor back returns the next matches without repeats.
- `list`: every stored *record* whose text contains the query terms (whole-token match, `match`
  all/any, optional `kind`), in a stable order, with `total`, `has_more`, `next_cursor`,
  `truncated` and a token budget per page; `count_only` returns just the total. It is a
  deterministic scan of structured memory, so it can count; facts that were never saved as records
  live in transcripts, which `history` pages. An empty result lists `term_hits` per term.
- `source` with `limit` (characters, up to 12000) and `cursor` reads a whole chat message a slice at a
  time; without them it returns the short excerpt as before.
- `recall` stays a ranked top-k under a token budget; when more candidates may exist or the budget cut
  results it says so (`may_have_more`, `truncated`, `omitted`) and points to `list`/`history`.

Programmatic extraction/checkpoint callers can use:

```python
provider.ingest_memory(
    {"content":"User prefers concise Rust examples","kind":"semantic","tags":["rust"]},
    session_id="original-session-id", message_uid="original-durable-message-uid",
)
package = provider.recall("Rust preferences", token_budget=1000)
```

If a tool caller lacks the current message UID, provenance references the original
session rather than inventing a message ID. Source resolution prefers the original
session and can follow the same durable message UID into a copied/rotated session.
Each profile's records live under `hermes:<profile id>`; the id is persistent and kept in
`memd/identity.json` inside the profile (see `profile_ids.py`), so moving, restoring or transferring a
profile keeps its memories, a clone inherits them into its own store, and independent profiles never share an
id. A profile that predates the file adopts the namespace its store already holds (nothing is rewritten);
a copy served by a shared daemon (explicit non-default endpoint) while its original exists gets a new id.
Profiles are resolved at each call, including an A→B→A multiplexer cycle. Caller-provided IDs are rejected by the bridge so they
cannot overwrite a memory in another namespace; trusted daemon administration still
supports updates by ID. Writes are disabled for non-primary agent contexts.

`sync_turn` remains a no-op: ordinary conversation is neither copied nor embedded.
The static system prompt block is empty. Context appears only in an explicit tool
result; the bridge never mutates the prompt or injects conversation messages.

### Experimental core profile (opt-in)

The fork also has an experimental, default-off prompt mode. Enable it in a
synthetic test profile with `memory.experimental_core_profile.enabled: true`
and an optional `memory.experimental_core_profile.token_budget` (default 300).
At session prompt assembly, the existing `hermes-memd` provider compiles a
small profile from the active profile's private Rust namespaces. It prioritizes
user-profile records and explicitly categorized preferences, constraints,
projects, and decisions; expires/superseded, episodic, sensitive-tagged, and
strict threat-scan matches are omitted or blocked. Source category and update
date accompany included facts. The profile is regenerated on a new session or
sanctioned prompt rebuild, so removing, superseding, or expiring a record takes
effect then. No LLM call generates it. B1 remains unchanged when the key is
absent or false. In B2 only the redundant native MEMORY.md and USER.md prompt
blocks are replaced; `memd_memory`, scopes, and ContextBuilder remain active.

The provider tokenizer is not available at prompt assembly, so the default
budget uses Hermes' rough token estimator. A future caller may supply a model
token counter. The manifest lists only categories observed in that active
namespace; when the inventory exceeds memd's existing response cap, a bounded
topical retrieval fallback builds the profile and the manifest describes only
the observed records.
The ContextBuilder uses Hermes' shared rough token estimate with 25% safety padding
unless a caller supplies a counter. This is not an always-on LLM extractor or Prime algorithm.
Selection is deterministic and bounded by the retrieved top-k. Optional utility
thresholding and freshness checks add no model calls or embeddings. Raising the
fallback ceiling can return more memory on models with smaller context windows;
choose it only when the caller knows adequate room is available.

The daemon's legacy `search_sessions` hook remains empty for backward compatibility;
the optional Python bridge owns read-only access to the user's original session DB.
No original transcript writes, migrations or lifecycle changes are introduced.

## Live context budget and historical retrieval

For `memd_memory`, Hermes passes cached context-window metadata plus provider-reported
prompt and completion usage from the immediately preceding request. The bridge
subtracts that occupancy, the configured next-response reserve, a 1,024-token safety
margin, and bounded room for tool-result wrappers/other tool results. It divides
remaining room across parallel memory calls and applies the requested detail budget
and `hard_token_cap`. The old `safe_available_tokens` value (default 1,000) remains
the fallback only when reliable occupancy is unavailable. Unknown model limits do
not get inferred from model names or trigger metadata network probes.

Before sending, Hermes checks the complete API-copy prompt, including messages and
tool schemas, against cached context metadata. If needed, it trims only the
`memd_memory` result text; the transcript and other tool results are unchanged.
Hermes' existing pressure/compaction flow remains authoritative. This is a
conservative estimate: tool schemas and next-call wrappers are estimated, and exact
future content is unknowable before all tools return. No memory text is inserted
twice.

The Hermes boundary currently has no provider-selected tokenizer. Counts use
`agent.model_metadata.estimate_tokens_rough` and are padded in the ContextBuilder;
diagnostics identify this as an estimate, not exact tokenizer output. A direct
caller can supply its own counter, which is applied to final JSON formatting, IDs,
provenance and separators. Each retrieved candidate is serialized and counted once;
retrieval is bounded to at most 100 per namespace.

Subagents can opt into independent, read-only recall with `delegation.memd.enabled: true`
in `config.yaml`; it is disabled by default. A child receives this capability only
when its parent currently has the `hermes-memd` tool exposed. The child initializes
only that provider, keeps the native `memory` tool disabled, and cannot remember or
mutate stored records. Its `history` action is restricted to the immediate parent's
session. A `source` reference must have been returned by that child's own recall or
authorized history result. The child uses its own context usage and the same shared
daemon, profile namespace, retrieval ranking and `ContextBuilder` budget.

Rust stores optional `superseded_by` in the record payload and indexed column
(migration 003). Links must resolve inside the same namespace, access scope and
agent; self-links, missing targets, cross-scope links and cycles are rejected in the
write transaction. Default retrieval omits superseded records. Historical requests
may set `include_superseded: true`; returned historical context retains the link and
source provenance. Deleting a replacement clears its incoming links, preserving
older facts without claiming they are current. Supersession is explicit; timestamps
alone never remove stable historical facts.

Utility cutoff calibration remains opt-in (`minimum_utility_per_token: 0`). RRF is
rank-normalized and never treated as a probability. The synthetic comparison below
measures packaging cost only, not semantic quality or task success. Keep the cutoff
disabled unless a manually labeled, held-out query set shows required evidence
remains covered while reducing tokens.

Latest local 100-run synthetic receipt (120 identical candidates across variants,
10 manually designated required IDs and 21 relevant IDs; estimates use UTF-8 bytes
/ 4): fixed 1,000-token package returned 1,000 tokens, selected 20, retained 5/10
required (0.50 required coverage; 0.381 relevant recall), 18.183 ms median and
216,128-byte Python traced peak. A 700-token ceiling returned 695 tokens (30.5%
fewer than fixed), selected 14, retained 4/10 required (0.40 coverage; 0.286
relevant recall), 141.590 ms and 185,472 bytes. Adding a 0.002 utility cutoff
returned the same 695 tokens and evidence (124.642 ms, 187,633 bytes). This fixture
therefore shows a token/RAM reduction from a smaller ceiling with lost labeled
evidence; the cutoff added no measured reduction. It does not justify enabling the
cutoff or claim semantic quality. Timing varies on a shared Windows host; Python
tracemalloc excludes Rust and whole-process RSS. Run
`python memd/scripts/benchmark_context_builder.py` to reproduce.

## Reproducing follow-up checks

```powershell
./memd/scripts/windows.ps1 -Action test
$env:MEMD_BIN = (Resolve-Path memd/target-gnu/debug/memd.exe).Path
$env:MEMD_TEST_MODEL_DIR = (Resolve-Path memd/models/all-MiniLM-L6-v2).Path
$env:MEMD_TEST_ORT_DYLIB = (Resolve-Path memd/onnxruntime/onnxruntime-win-x64-1.31.1/lib/onnxruntime.dll).Path
memd/.tmp-build/python-tests/Scripts/python.exe -m unittest discover -s memd/tests -v
```

The test environment was created with Hermes PM (`python -m pm.build_env`), not raw
pip/uv. To run the canonical wrapper in Git Bash, explicitly include its Unix tools:

```bash
export PATH=/usr/bin:/bin:$PATH
export HERMES_PYTHON="$PWD/memd/.tmp-build/python-tests/Scripts/python.exe"
bash scripts/run_tests.sh memd/tests/test_hermes_bridge.py memd/tests/test_persistent_client.py -j 2
```

The wrapper deliberately scrubs real-model opt-in variables, so its synthetic
integration run complements the explicitly enabled real-model unittest run.
Native Unix tests are included but skip on Windows; no WSL distribution is installed
on this machine. Native MSVC/Unix proof still requires those respective environments.
