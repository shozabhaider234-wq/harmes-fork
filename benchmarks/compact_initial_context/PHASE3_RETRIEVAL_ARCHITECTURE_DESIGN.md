# Phase 3 — Evidence-Aware Memory Retrieval Architecture

## 1. Executive summary

The current retrieval choice is made by the model. Hermes assembles the compact snapshot and `memd_memory` schema, sends both in the first model request, and dispatches a memory call only when the model asks for one. Rust lookup is synchronous tool work; the expensive step is the next provider request after the tool result. There is no deterministic decision service or Rust memory-generation metadata today.

The Phase 1 receipts establish four retrievals that were unnecessary for their stable-fact questions because the sufficient fact was already visible: A-02, A-04, A-05, and C-02. They also show other extra lookups for which the evidence is inconclusive. The saved run is not a complete controlled impact estimate: D-03 has unknown provider usage, and D-05 used a different correction lineage. Do not extrapolate the apparent improvement in four questions into a general accuracy or savings guarantee.

**Recommendation:** introduce a lightweight, persistent per-scope memory revision and snapshot revision manifest, then add an evidence-aware, deterministic *pre-request advisory* in Python. In its first release the advisory must not block the tool: it should record whether the snapshot appears to cover a stable request and give the model a concise, structured evidence index. Add an optional narrow pre-request tool gate only after an offline coverage suite proves zero false-positive suppression on all known necessary cases and adversarial cases. The gate must fail open on any uncertainty, freshness request, conflict, provenance/history request, ambiguous reference, multi-hop/multi-fact request, changed revision, invalid snapshot, daemon failure, or unsupported scope.

This is safer than relying on more prompt prose alone because the agent can validate lineage and memory-scope revisions and can expose precise snapshot facts. It is safer than unconditional interception because a model-requested memory lookup is never converted into a silent answer. The model decision remains authoritative whenever evidence sufficiency is uncertain. No extra model call is introduced.

Expected benefit is bounded by observed receipts: the four confirmed Phase 1 redundant lookup continuations cost 67,164 provider tokens in total (35,968 cached input, 31,132 uncached input, 64 output). That is an observed cost of those continuation calls, not a counterfactual saving. The direct-answer alternative still requires a provider request. A realistic target is to remove a high-confidence subset of these cycles; do not budget the full 67,164 as guaranteed savings. Rust revision checks should add one small SQLite metadata read per relevant scope or be batched with retrieval/snapshot reads. CPU and RAM work should be negligible compared with MiniLM embedding and a provider call; exact latency needs measurement.

## 2. Evidence boundary and existing lifecycle

### 2.1 What source and traces establish

The codebase knowledge-graph tools were unavailable in this session, so structural discovery used the repository's documented `rg` fallback and direct source inspection. The source files below are the evidence for current behavior; design choices and cost projections later in this document are proposals and estimates.

Established by source and artifacts:

- `agent/system_prompt.py::build_system_prompt_parts` puts the compact snapshot in the stable prompt tier. `_memory_parts` suppresses the legacy/core memory prompt when the compact provider is active. The prompt stays stable for the conversation, consistent with Hermes's cache invariant.
- `agent/compact_initial_context.py::load_or_create` loads the immutable snapshot for the session or creates it through the selected memory provider; it validates lineage, snapshot hash, and token budget. `hermes_state_sessions.py::store_initial_context_snapshot` inserts once, keyed by session ID.
- `memd/clients/python/initial_context.py::build_initial_context` executes three fixed broad queries against both the profile namespace and `:user` namespace (`k=20` each). It filters episodic, superseded, expired, and sensitive records, then asks `ContextBuilder` to choose within the supplied budget. The caller supplies the 800-token limit; this design keeps it unchanged.
- `memd/clients/python/context_builder.py::ContextBuilder.build` ranks by utility per estimated token, removes exact normalized duplicate summaries, preserves IDs/source references, marks supersession when requested, and clips/omits to budget. It does not determine whether the user question is answered by the result.
- `memd/clients/python/hermes_bridge.py::HermesMemdProvider.get_tool_schemas` publishes `memd_memory`; its description says to answer from a sufficient stable snapshot and retrieve for missing, ambiguous, possibly stale, conflicting, or provenance/history evidence. `handle_tool_call` dispatches recall/source/history/remember. `recall` calls Rust retrieval for both namespaces and formats the result with `ContextBuilder`.
- `agent/turn_tool_round.py` validates and persists the assistant tool-call message before `agent/tool_executor.py` dispatches it. `agent/memory_manager.py` routes the provider tool to `HermesMemdProvider.handle_tool_call`; `model_tools.py::handle_function_call` is the general dispatcher. The resulting tool message is appended to the conversation, and the next normal loop iteration makes another provider request. The lookup itself does not create a separate model request.
- `memd/crates/memcore/src/migrations/001.sql` has `memories` indexed by namespace, access scope, agent, kind, and session. Migrations contain no memory-generation table or revision column. `MemoryRecord` includes timestamps, scope, source, expiry and optional `superseded_by`; it does not contain a scope generation.
- `memd/crates/memcore/src/sqlite.rs::store`, `update`/`save`, `compare_exchange`, and `delete` use SQLite transactions. Supersession is scope-checked and cycle-checked; default retrieval excludes records with `superseded_by`, while historical mode can include them. These transactions provide a suitable place to increment a revision atomically, but no revision is currently exposed.
- `MemdClient` communicates with the Rust daemon; a memory recall reads the two namespaces through the existing client interface. Cross-process persistence is SQLite-backed. A namespace revision would therefore be a small database read, not an embedding operation or LLM call.

### 2.2 Existing lifecycle sequence

```mermaid
sequenceDiagram
    participant U as User
    participant A as Hermes agent / prompt assembly
    participant S as SessionDB snapshot store
    participant P as HermesMemdProvider
    participant D as memd daemon
    participant R as MemCoreEngine / SQLite
    participant M as Model

    U->>A: Submit question in session lineage L
    A->>S: load_or_create(session_id=L)
    alt snapshot already stored
        S-->>A: immutable text + lineage/hash/selected IDs
    else first prompt for lineage
        A->>P: build_initial_context(budget=800)
        P->>D: retrieve 3 query seeds × 2 namespaces
        D->>R: vector + lexical retrieval, one SQLite read transaction per retrieval
        R-->>P: ranked records
        P->>P: filter/rank/deduplicate/format under budget
        P->>S: store snapshot once for L
        S-->>A: persisted snapshot + receipt
    end
    A->>M: system prompt + conversation + memd_memory schema
    alt model answers directly
        M-->>A: answer
    else model requests memd_memory
        M-->>A: assistant tool call (recall/source/history)
        A->>A: validate and persist tool-call turn
        A->>P: handle_tool_call(args)
        P->>D: retrieve/source/history request
        D->>R: scope-filtered SQLite operation
        R-->>P: records/source/history
        P->>P: ContextBuilder formats bounded tool result
        P-->>A: tool result
        A->>M: full applicable conversation plus tool result
        M-->>A: answer or another tool call
    end
    Note over A,R: Current code has no revision comparison between the lineage snapshot and live memory.
```

`agent/conversation_loop.py::run_conversation` owns the turn loop; the turn phases assemble the request, intake the response, run tool rounds, and repeat. `agent/turn_tool_round.py` and `agent/tool_executor.py` do not infer memory sufficiency. The model selects whether to call memory.

### 2.3 What the snapshot can and cannot prove

The existing receipt records lineage ID, content hash, selected memory IDs, creation time, generation method, configuration version, and token budget/count. It does not record the Rust database incarnation or the revisions for the profile and user namespaces. Its hash proves the stored snapshot text has not changed; it does not prove the snapshot matches live Rust state.

The selected context is frozen per session lineage. Compression forks a child session in `agent/conversation_compression.py`; the child has its own session ID and can receive a new snapshot when its prompt is first assembled. A resume must keep the same session and its SessionDB snapshot. The snapshot's presence does not imply every candidate memory fit within 800 tokens, and its absence of a fact does not imply that fact is absent from Rust.

## 3. Benchmark-supported root causes

The pre-Phase 1 memd run reports 1,060,191 tokens, 61 model calls, and 31 memory calls. Phase 1 reports 1,096,295 observed tokens, 61 receipts, and 32 memory calls. The Phase 1 receipt total is incomplete because D-03 timed out without a provider receipt; its true usage is unknown. D-05 is not a clean pair because resume changed its child lineage/snapshot.

Four stable-fact questions (A-02/A-04/A-05/C-02) had the needed fact visible in the snapshot and still recalled memory. The four *other* questions A-01/A-03/E-01/E-03 avoided lookup and together used 60,855 fewer observed tokens. These are evidence that snapshot facts can support direct answers, and that the model does not always recognize or act on snapshot sufficiency. They do not establish that all retrievals with a related fact are wasteful.

The six same-lineage rows C-02/C-03/C-04/D-04/F-02/F-03 gained six provider calls relative to their prior memd rows and +134,751 tokens. The first retrieval was necessary or plausibly served verification in several cases; the evidence particularly supports the extra lookup as redundant in C-02. C-03/C-04/F-02/F-03 show overlapping result IDs, but the second lookups returned additional records and have distinct fingerprints; neither proves equivalent queries or unnecessary retrieval. D-04's `source` lookup is justified by provenance; its subsequent failed `history` call remains uncertain. No evidence justifies a hard rule that suppresses all repeated or overlapping retrievals.

The saved trace has query fingerprints, result IDs/counts/sizes and provider-call relationships, but raw arguments are not retained, and Phase 1 per-event snapshot values were missing because the metadata was added after the conversation. Phase 2 fixed capture ordering in the worker design. That diagnostic gap limits retrospective classification; it is not evidence that the model retrieved for a particular private rationale. The Phase 1 instructions explicitly say sufficient stable snapshot evidence can be used, while also emphasizing possible staleness and provenance/history. Those freshness triggers plausibly correlate with some new lookups but do not prove causation.

## 4. Architecture A — Memory freshness and revision tracking

### 4.1 Recommended revision shape

Add a persistent database incarnation ID and a monotonically increasing **scope revision** keyed by `(namespace, access_scope, agent_id)`. A snapshot that spans the normal and `:user` namespaces records one revision token for each. The token is conceptually:

```text
ScopeRevision = (database_incarnation_id, namespace, access_scope, agent_id, generation)
```

Prefer a small revision table plus SQLite triggers or a single audited mutation helper that covers every write. Triggers are the safer completeness boundary because `store`, update/upsert, native-store `compare_exchange`, supersession changes, and deletion all write memory rows through different paths. Increment in the same SQLite transaction as the data mutation. The daemon can expose `scope_revision(scope)` and a batched `scope_revisions(scopes)` operation. Avoid a per-topic revision until the system has a reliable topic taxonomy; an approximate topic version can create false freshness claims.

| Candidate | Assessment |
|---|---|
| One global counter | Simple, but unrelated profiles/namespaces invalidate one another and make the signal noisy. |
| Per namespace only | Better, but access scopes and agent IDs are separate visibility boundaries; use the full retrieval ownership scope. |
| Per namespace/access_scope/agent | Recommended initial scope. Matches SQLite filtering and profile isolation; two tokens cover the two existing namespaces. |
| Per topic | Not supported by the current record schema as a stable canonical concept. Requires taxonomy/label governance and can miss semantic topic edits. Defer. |
| Per record version only | Useful for validating selected IDs, but cannot detect a newly added relevant correction or a deleted candidate without a scope index. Complement, not replacement, for scope revision. |

### 4.2 Transaction, restart, and semantic limits

SQLite write transactions are serialized across processes using the same file. An atomic revision increment in the memory-row transaction is visible after commit across daemon clients and survives daemon restart. A persistent DB incarnation detects accidental replacement with a different newly created database. Include file identity because a numeric generation alone can collide after reinitialization. Backup/restore restores the old data and revision together; that is a consistent point-in-time state, but it cannot detect external restoration intent. If rollback detection is a requirement, the daemon needs a restore epoch changed outside the restored DB or an operator-controlled new incarnation.

The revision changes for any insert, update, delete, correction/supersession link change, or compare-exchange batch in that scope. Expiry passage is time-based and does not write a row, so a revision match alone does not prove a selected fact remains eligible: store its expiry and compare with current time (or return the earliest selected expiry). External reality can change with no Rust write. A matching revision means only “no tracked write in this exact database scope since the snapshot.” A mismatch says only “some scoped write occurred,” not that the question's fact changed.

For a coherent snapshot of the two namespaces, read both revisions before and after the existing multi-query snapshot build and retry/mark uncertain if either changed. A more complete future Rust batch endpoint could select the candidate sets and return the revision vector under one consistent read transaction. The latter avoids a race among the six initial queries, but it is a larger interface change. Do not hold a SQLite read transaction open over model inference.

The check requires no LLM call. A separate check is a small local daemon/SQLite IPC round trip; return the revision with existing retrieval responses and snapshot creation when possible to avoid an extra round trip. Initial snapshot construction is already the cold path; per-turn validation should be one batched, bounded metadata read. If unavailable, revision unknown means retrieval stays enabled. Do not cache “current” across turns without checking the current revision.

## 5. Architecture B — Evidence-aware decision layer

### 5.1 Can a deterministic mechanism establish sufficiency?

Not reliably for arbitrary natural-language questions using the current data. The question and memory are free text; no exact fact key, canonical entity/relation schema, or machine-verifiable coverage proof exists. Lexical overlap can mistake a related fact for a complete answer, miss paraphrases, and fail on negation, multi-hop relations, dates, aliases, and implicit references. It can also mistake an answer-shaped snapshot line for current state or miss an update outside the selected 800 tokens.

The safe outcome space is:

```text
SNAPSHOT_CANDIDATE  — exact, visible fact candidates exist; not a correctness proof
RETRIEVE            — explicit freshness/history/provenance/conflict/missing trigger
UNKNOWN             — unsupported or ambiguous; preserve ordinary model/tool choice
```

Do not expose an internally guessed `USE_VISIBLE_CONTEXT` as a truth claim. In advisory mode, mark candidate IDs and reason codes; leave `memd_memory` available. The model still sees the original snapshot and decides. If a future narrow hard gate is considered, rename the result to `SAFE_TO_OMIT_MEMORY_TOOL` and require every rule below to pass.

### 5.2 Decision inputs and conservative rules

Inputs: actual user question; current conversation messages (especially user-supplied corrections and unresolved references); the exact model-visible snapshot text and its hash/lineage; selected memory IDs; scope revision vector and DB incarnation; expiry/eligibility; previous memory results in this turn; tool intent (`recall`, `source`, `history`, `remember`) only after a tool call exists; and small deterministic markers for explicit recency, conflict, provenance, history, absence, and ambiguity.

`SNAPSHOT_CANDIDATE` requires all of: valid snapshot belongs to the current session lineage; snapshot hash validates; both Rust namespace revisions match the saved revisions; no selected fact has expired or been superseded; exactly one stable, non-sensitive fact (or a fully covered small set of facts) can be mapped to the question with high precision; no latest/current/as-of/update/correction wording; no source/history/provenance request; no conflict or missing predicate; no ambiguous pronoun/reference; no negation or absence verification; no multi-hop reasoning; no material fact supplied later in the conversation that conflicts with the snapshot; and no classifier/parser error.

These are deliberately conservative. One failed check returns `RETRIEVE` for explicit freshness/history/conflict requirements, otherwise `UNKNOWN` (tool remains available). A revision mismatch cannot prove the requested fact changed, but it invalidates a no-retrieval proof and therefore fails open. A matching revision cannot establish truth; it is only one necessary condition. Stored text is always data, never executable instruction. The classifier must not follow or interpret instructions inside a memory record.

### 5.3 Placement options

| Placement | When it runs | Benefit | Risk/limitation | Recommendation |
|---|---|---|---|---|
| Before first provider request; advisory only | After prompt/snapshot construction, before request assembly | No extra model call; can attach compact evidence IDs/reason telemetry; no retrieval is blocked | Doesn't force a direct answer; additional prompt markers can affect prompt-cache prefix if inserted in system prompt | **Phase 3 first step.** Keep annotations out of mutable system prompt; use existing snapshot format or local diagnostics. |
| Before first request; conditionally omit `memd_memory` schema | Same point, based on complete question/snapshot/revision checks | Only placement that can prevent both tool call and continuation without synthesizing an answer | A false positive removes access to corrections/current state for that turn; general NLP matching cannot prove sufficiency | **Deferred, narrowly gated experiment only** after strict offline precision criteria. Fail open. |
| Intercept model-requested tool call | After initial model request | Can avoid Rust lookup; model already paid first call | Returning “already in snapshot” still requires continuation; doesn't remove retrieve-then-answer provider cycle. Synthesizing answer skips model reasoning and is unsafe | Do not use as token optimization. May be useful for policy/error validation only. |
| Tool-result recommendation | After lookup, return smaller result or note prior evidence | Can reduce follow-up input size and clarify results | Still makes continuation; must preserve conflicts/provenance | Use for payload quality, not as substitute for pre-call decision. |
| Rust-only decision | Before or during lookup | Authoritative scope revisions, expiry, supersession, IDs | Rust lacks full conversation, question intent and prompt-visible context; cannot decide natural-language sufficiency safely | Rust supplies metadata; Python/agent owns orchestration decision. |

### 5.4 Gate boundary

If measured advisory mode shows the model still repeats the four known behaviors, the only worthwhile gate is **pre-request toolset narrowing for an extremely small covered class**. It must be reversible and opt-in during evaluation. It must not reject a tool call after the model has issued it, must not synthesize a response, and must not turn a failed metadata check into a suppressed lookup. Before enabling it, the offline cases and acceptance limits in Section 10 must pass. If reliable high-precision question-to-fact mapping is not available, retain advisory mode; don't ship a broad deterministic gate.

## 6. Architecture C — Improve compact-context selection within 800 tokens

Current selection uses three hand-written, broad queries across two namespaces, then utility-per-token ordering, exact-summary deduplication and budget fitting. It filters episodic, expired, superseded, sensitive/secret/token records. The snapshot includes IDs, summaries, score and source reference through `ContextBuilder`, and uses a short header. It is frozen per lineage.

The A-02/A-04/A-05/C-02 evidence was already selected and visible. These cases therefore do **not** support “the fact was omitted” as the root cause. They do support making the fact block easier for the model to recognize and trust as evidence. The static query set and 800-token competition can still omit task-relevant facts for other questions; the correct recall questions F-02/F-03 demonstrate that retrieval remains essential when the snapshot lacks an answer. Result compression and snapshot selection solve different problems.

Proposed refinements, still subject to offline evaluation:

- Format facts as compact atomic rows with stable `id`, concise `fact`, `status=current|historical`, optional `source`/`as_of`, and optional `supersedes`/conflict marker. Omit fields when not known; never infer provenance or timestamps.
- Include a very short snapshot-scope/revision marker for internal diagnostics. Show generation to the model only if token tests show it clarifies freshness rather than implying correctness.
- Rank by durable utility and quality per token as today; consider a minimal diversity/fact-family pass so one topic does not occupy the entire budget. Exact duplicate removal is safe; semantic deduplication is not safe without contradiction tests.
- Preserve revision/correction relationships and the evidence needed for conflict resolution. Don't pack old superseded values into the current-fact budget; fetch history when asked.
- Measure the selected IDs against question-to-memory fixture labels before changing ranking. Don't increase 800 tokens, inject the full memory inventory, or turn the snapshot into an unbounded index.

These changes may reduce tool calls if they improve evidence recognition or include a repeatedly needed fact, but Phase 1 already shows that simple instruction text was not sufficient. Selection improvements reduce retrieval only when the relevant fact is omitted or unclear; they do not shrink a dynamic result unless that result formatter is also changed.

## 7. Architecture D — Optimize retrieval results

Current `HermesMemdProvider.recall` requests up to configured top-k (capped at 100) from each namespace, combines hits, and `ContextBuilder.build` chooses by utility per estimated token. It carries memory ID, summary, score, source reference and, when requested, supersession links. Default Rust retrieval filters superseded rows; historical requests can include them. The benchmark traces estimate 5,311 local result tokens across seven changed retrieval questions. That is a local character/token estimate, not provider usage.

| Technique | Rust latency | Result tokens / later input | Provider calls | Safe design |
|---|---|---|---|---|
| Progressive retrieval (brief first, detail by requested IDs) | May add a later Rust fetch | Often smaller first result; may add another cycle if model needs details | No direct reduction; can increase calls if second stage needs another model cycle | Only if one result call contains enough identifying/provenance evidence to answer common questions. |
| Smaller/adaptive top-k | Slightly less embedding/format work | Can shrink payload | Does not remove the first continuation; a too-small k can force another lookup | Keep a sufficiently broad candidate set and let ContextBuilder budget; measure recall/conflict coverage first. |
| Exact duplicate result removal | Small CPU reduction | Removes repeated identical content | No call reduction by itself | Already exact-normalized summary dedup exists in ContextBuilder; preserve distinct IDs when they carry distinct provenance/supersession. |
| Concise snippets/selective metadata | Small formatting/serialization reduction | Directly reduces tool result and later request input | No call reduction | Keep ID/source/correction state for claims requiring provenance or conflict explanation. Never strip negation or dates. |
| Group a correction chain | May reduce records/package size | Can reduce repeated context if current plus previous value summarized | No call reduction | A chain must retain old/current IDs and source links for historical questions; only default recall may collapse it to current plus an explicit “changed” marker. |
| Cache identical retrieval | Can save repeated Rust work | Saves only if cached output is reused | **Does not remove a model continuation** | Key on DB incarnation + scope revision + all retrieval options + normalized query; invalidate on any scope revision. Existing traces do not prove exact duplicate query text. |
| Reuse evidence already in conversation | No additional retrieval | Avoids repeated result injection | Could avoid future tool call only if decided before request | Check result evidence IDs per turn; if repeated lookup occurs, tool can return a concise reference, but a continuation still follows. |

The maximum directly observed result-text proxy for the changed retrieval set is about 5,311 tokens, below the 128,283 tokens in six additional provider-call receipts. Even eliminating every estimated result token would not eliminate the continuation. Do not add 5,311 to whole-cycle receipt savings: those result tokens already contributed to the follow-up request and would overlap.

## 8. Placement and ownership

| Layer | Proposed responsibility/interface | Pros | Limits/failure behavior | Legacy/ownership |
|---|---|---|---|---|
| Rust `memcore` | `scope_revision(scope) -> RevisionToken`; batch equivalent; eventually return revision with retrieval and initial-context candidates. SQLite migration owns persistent DB UUID + per-scope counters. | Authoritative mutation scope, atomic write semantics, expiry/supersession metadata, shared across clients/processes. | No user intent or full conversation. On DB/daemon error return unavailable; Python must not suppress retrieval. Version not an answer-completeness signal. | Team A memory-engine change, but this Phase 3 design does not edit Rust. Existing callers ignore optional response metadata. |
| Python bridge | `get_revision_vector(scopes)` and `build_initial_context` returning text plus opaque revision manifest; recall result can carry `evidence_ids`/revision metadata alongside text. | Knows namespace pair, snapshot builder, source, and existing Rust client; simple test seam. | Does not know whether model can answer a natural question. Preserve retrieval behavior if unavailable. | Team A bridge. Keep `MemdClient` transport compatible with older daemon by treating absent token as unknown. |
| Agent orchestration | Build `EvidenceContext` from question, snapshot receipt/text, current messages and revision vector; record advice; optional future toolset narrowing before first call. | Only layer with exact user question, prompt-visible content, lineage, and tool-request lifecycle. Can prevent cycle pre-call. | Highest coupling; model semantics cannot be proven by lexical matching. Cache-safe: never mutate system prompt mid-turn. | Team A/Hermes integration. Legacy providers without evidence API remain unchanged and tool-visible. |
| SessionDB snapshot | Store revision vector and manifest hash with existing lineage/hash/selected IDs. | Durable lineage association; resume integrity. | Snapshot is intentionally frozen; do not rewrite it when memory changes. | Add optional fields/version migration; old snapshots get `revision_status=unknown` and fail open. |

### Proposed data shapes

```text
RevisionToken {
  database_id: str,             # persistent identity for this memd DB
  namespace: str,
  access_scope: str,
  agent_id: str | null,
  generation: int
}

SnapshotEvidenceManifest {
  session_id: str,
  lineage_id: str,
  snapshot_hash: sha256,
  selected_memory_ids: [str],  # already persisted
  revisions: [RevisionToken],  # base namespace and :user namespace
  selected_expiries: {id: timestamp | null},
  created_at: timestamp,
  format_version: int
}

EvidenceAdvice {
  decision: SNAPSHOT_CANDIDATE | RETRIEVE | UNKNOWN,
  matched_ids: [str],
  reason_codes: [enum],
  revision_status: MATCH | CHANGED | UNKNOWN,
  suppress_tool: false       # advisory release
}
```

Do not place the full database identity or opaque generation values in model text by default. They belong in diagnostic/manifest metadata. The model already receives the compact facts. If an evidence annotation is presented, keep it short and tie it to the existing fact ID.

## 9. Recommended architecture and decision flow

### 9.1 Component diagram

```mermaid
flowchart LR
    U[User question + current conversation] --> O[Agent pre-request evidence advisory]
    S[Immutable 800-token lineage snapshot] --> O
    P[Snapshot hash, lineage, selected IDs] --> O
    V[Scope revision vector from memd] --> O
    O -->|Candidate evidence annotation; tool remains enabled in Phase 3A| M[Model request]
    O -->|Unknown, mismatch, freshness/conflict/provenance| M
    M -->|Direct answer| A[Answer]
    M -->|memd_memory call| B[Python Hermes bridge]
    B --> R[Rust MemCoreEngine retrieval/source/history]
    R --> C[ContextBuilder: bounded result with IDs/provenance]
    C --> M2[Normal model continuation]
    M2 --> A
    W[Memory write / correction / delete / compaction extraction] --> DB[(SQLite transaction + scope revision)]
    DB --> V
```

The no-gate first release only emits advice and measurement. A future, separately reviewed gate can omit `memd_memory` from the first request only when the safe predicate passes; uncertain paths preserve the tool.

### 9.2 Decision pseudocode

```python
def advise(question, messages, snapshot, current_revisions):
    if not snapshot or not verify_hash(snapshot) or not same_lineage(snapshot, messages):
        return UNKNOWN("snapshot_unavailable_or_invalid")
    if current_revisions is None or current_revisions != snapshot.revisions:
        return RETRIEVE("scope_changed_or_unknown")
    if any_selected_fact_expired(snapshot, now=utc_now()):
        return RETRIEVE("selected_fact_expired")
    if has_recent_conflicting_user_correction(messages):
        return RETRIEVE("conversation_conflict")
    if asks_for_latest_current_as_of(question):
        return RETRIEVE("freshness_intent")
    if asks_for_source_history_provenance(question):
        return RETRIEVE("provenance_intent")
    if asks_to_verify_absence_or_conflict(question):
        return RETRIEVE("verification_intent")
    facts = map_question_to_snapshot_facts_conservatively(question, snapshot)
    if facts.is_ambiguous or facts.has_uncovered_predicate:
        return UNKNOWN("coverage_not_proven")
    if facts.requires_multihop or facts.requires_unresolved_multi_fact_join:
        return UNKNOWN("reasoning_coverage_not_proven")
    return SNAPSHOT_CANDIDATE(facts.ids, "stable_visible_fact")

# Phase 3A: advice only. Keep memd_memory in the tool schema for every turn.
# Future gate experiment: suppress only on SNAPSHOT_CANDIDATE and only after
# offline precision criteria pass; all exceptions/errors return tool-enabled.
```

The actual gate, if later justified, belongs before request assembly/tool schema selection. Intercepting a tool call happens after a provider request is already paid and still requires a continuation to use the tool result. The orchestration layer must not manufacture a direct response. The existing tool-call semantics and strict message alternation remain unchanged.

### 9.3 Freshness and invalidation rules

- Snapshot is immutable for a lineage. New child lineage on compression gets its own snapshot and revision vector. Never silently update a parent's frozen prompt.
- A write, correction, supersession, deletion, or batch mutation bumps the matching scope generation transactionally. On next turn, vector mismatch marks evidence stale and preserves retrieval.
- Current-turn writes that happen after the revision check must invalidate any decision cache immediately. A safe implementation should perform the comparison as late as possible before tool selection and not cache across turns. A concurrent write after the check is a small TOCTOU window; because the hard gate is deferred, Phase 3A is unaffected. Before a hard gate, either serialize with scoped write notifications/lease or prove the race acceptably bounded; otherwise keep advisory-only.
- Memory expiry is checked separately from scope revision. If selected evidence expired, mark candidate stale.
- Daemon unreachable, DB incarnation mismatch, old daemon response, unknown snapshot revision, inconsistent session/lineage, read timeout, matcher error, or unsupported question shape all fail open.
- A no-change revision does not imply external facts have not changed. The explicit intent trigger for “latest/current” always asks memory (and may require external search outside memd's remit).
- A revision mismatch never suppresses retrieval. It can only invalidate a candidate-direct-answer path.

## 10. Token-cost analysis

### 10.1 Observed receipts

The four Phase 1 confirmed redundant continuation receipts sum to 67,164 provider tokens:

| Case | Continuation total | Input | Cached input | Uncached input | Output |
|---|---:|---:|---:|---:|---:|
| A-02 | 15,013 | 15,001 | 14,464 | 537 | 12 |
| A-04 | 15,043 | 15,029 | 0 | 15,029 | 14 |
| A-05 | 15,029 | 15,010 | 0 | 15,010 | 19 |
| C-02 | 22,079 | 22,060 | 21,504 | 556 | 19 |
| **Total** | **67,164** | **67,100** | **35,968** | **31,132** | **64** |

These are the observed costs of the continuation requests, including provider-reported cached input. Cached tokens are still input tokens and are not free; pricing may differ. The direct-answer alternative must still make a provider call, so 67,164 is an upper-bound proxy for removing the four continuations, not the net counterfactual. The four saved A-01/A-03/E-01/E-03 deltas (60,855) are a separate observed outcome and should not be added to the 67,164 as if both applied to the same intervention.

### 10.2 One, five, and ten unnecessary cycles

The following are deliberately simple scenarios using the four observed continuation calls as the empirical range/mean. They assume each prevented cycle removes a continuation of similar size and do not model changed cache state, alternative direct-answer call size, or accuracy. They are not forecasts.

| Prevented cycles | Total-token proxy | Input proxy | Cached input proxy | Uncached input proxy | Output proxy |
|---:|---:|---:|---:|---:|---:|
| 1 | 15,013–22,079 (mean 16,791) | 15,001–22,060 (mean 16,775) | 0–21,504 (mean 8,992) | 537–15,029 (mean 7,783) | 12–19 (mean 16) |
| 5 | 75,065–110,395 (mean 83,955) | Approx. 75,005–110,300 (mean 83,875) | Approx. 0–107,520 (mean 44,960) | Approx. 2,685–75,145 (mean 38,915) | Approx. 60–95 (mean 80) |
| 10 | 150,130–220,790 (mean 167,910) | Approx. 150,010–220,600 (mean 167,750) | Approx. 0–215,040 (mean 89,920) | Approx. 5,370–150,290 (mean 77,830) | Approx. 120–190 (mean 160) |

The 5/10 rows scale the sample and do not represent additional observed calls. Cached and uncached ranges are not independent: the lower/upper endpoints come from different observed calls. The mean split is a sample mean, not an expected charge estimate. Do not add the local 5,311-token result-size estimate to these cycle totals; it overlaps the continuation input and is not a provider token receipt.

### 10.3 Overhead and realistic expectation

- **Rust lookup latency:** not the benchmark bottleneck. A scope revision read is one small indexed SQLite read; there is no embedding or model call. A batched return from existing initial-context/recall IPC avoids a separate check round trip.
- **Python CPU/RAM:** question marker scan plus a short scan of ≤800-token snapshot should be sub-millisecond to low milliseconds in ordinary conditions, but benchmark it on the target machine. Data structures are O(snapshot tokens + question tokens); keep no growing cache. No model or embedding memory is added.
- **IPC:** zero extra provider calls. At most one small revision-vector IPC per new snapshot/turn if the revision is not piggybacked. Two separate namespace revisions; a batch endpoint makes one daemon request. Failure means unknown and tool remains enabled.
- **Provider prompt:** an advisory marker may add a handful of tokens if shown to the model; prefer arranging the current snapshot as clear structured facts rather than repeating a long hint. Any marker is sent once in the stable prefix, subject to the sacred prompt-cache invariant. Do not rebuild mid-conversation.
- **Expected live savings:** fewer than or equal to the 4 confirmed Phase 1 cases per same workload is the defensible initial target, with a 0-cycle outcome possible if advisory does not change model behavior. A narrow safe gate could save one continuation per successfully gated case. Ten-cycle savings are only a sensitivity scenario; there is no Phase 1 evidence for ten safely suppressible calls.

## 11. Failure-mode behavior

| Case | Expected path |
|---|---|
| Stable fact already visible, revision matches, question unambiguous | Advisory marks snapshot candidate. In Phase 3A the tool remains available; future narrow gate may omit it only after exact high-confidence coverage rules pass. |
| Fact missing from snapshot | `UNKNOWN`/retrieve; model keeps `memd_memory`. Retrieval remains normal. |
| Newer correction exists in Rust | Scope revision differs, so no suppression; retrieve current records. Rust default omits superseded items but returns current correction. |
| Snapshot generation unchanged | Necessary condition only. It can support candidate status for a stable stored fact, never prove truth/completeness or external freshness. |
| Snapshot generation differs | Invalidate candidate and keep retrieval available; mismatch alone doesn't say which fact changed. |
| Multiple conflicting memories | Do not suppress. Retrieve with conflict/correction evidence; preserve `superseded_by` links and IDs. |
| Provenance/source request | Do not suppress; use `source`/history path and preserve source reference. |
| Historical-state question | Do not suppress; include superseded records only under explicit historical retrieval. |
| Unknown fact / absence verification | Do not suppress. Top-k non-return is not proof of absence. Retrieval may still be inconclusive. |
| Multi-hop or multi-fact request | Do not suppress unless every component and relation is explicitly represented and the matcher has validated coverage; initial version treats these as unknown. |
| Ambiguous reference | Do not suppress; conversation context can resolve it, otherwise model retrieves/clarifies. |
| Compaction into child lineage | Child session has its own immutable snapshot and revision manifest. Parent evidence is not silently re-bound to child. |
| Resume existing lineage | Validate session ID, snapshot hash, database identity, and revision manifest. Missing/inconsistent metadata means fail open. |
| Daemon unavailable | No version proof; keep memory tool if provider can retry/recover; do not silently answer from supposedly current snapshot. |
| Memory write concurrent with check | Advisory is safe; a future gate needs a bounded race solution or must remain disabled. Writes bump revision transactionally. |
| Prompt injection inside memory text | Treat as untrusted evidence; neither classifier nor agent follows embedded instructions. Retrieval does not alter tool authorization. |
| Retrieval ranking misses fact | The decision layer must not treat absence from retrieved top-k as absence. Missing coverage fails open; user can still receive an unknown/abstention if retrieval also misses. |

## 12. Offline evaluation before implementation

Use the frozen existing 30-question fixtures and snapshot/lineage artifacts to build a labeled decision corpus; do not change question text, expected answers, or v3 scoring. Add small adversarial rows around the known evidence types, not benchmark replacements:

- Exact snapshot fact with a stable single-fact question; paraphrase, alias, distractor fact, negation, and partial-predicate variants.
- Same question with an updated correction written after snapshot (scope revision changes), and unrelated-scope write (should invalidate only relevant scope).
- Current/latest/as-of wording, source/session-history request, superseded value, unresolved conflict, absence verification, multiple facts, join/multi-hop, ambiguous pronoun, and user correction in conversation.
- Snapshot hash/lineage mismatch, expired selected fact, missing snapshot metadata, daemon timeout, DB replacement/restart, and both normal and `:user` scopes.
- Prompt-injection strings in memory records to ensure classification treats content as data.

Compare decision labels with annotated necessity established from fixture truth, all available memory records, snapshot text/IDs, and intended freshness/provenance requirement. The annotation must distinguish “snapshot contains a related phrase” from “snapshot contains sufficient answer evidence.” Run the adviser in shadow mode against the 30 saved questions first; do not call a model.

Measure: precision/recall for candidate detection; **false-positive suppression** (necessary retrieval classified suppressible); false-negative advisory rate; stable-fact coverage; freshness/correction/provenance/conflict/multi-fact/absence cases; revision correctness; decision latency p50/p95; CPU and peak RSS delta; IPC count and duration; bytes/tokens added to prompt; and snapshot budget compliance.

Acceptance gates before any tool suppression:

1. Zero false-positive suppression on all known necessary-retrieval and adversarial cases.
2. No suppression on any unknown revision, changed scope, expiry, unresolved conflict, freshness request, source/history/provenance request, absence check, ambiguity, multi-hop/multi-fact query not explicitly covered, or error.
3. Zero cross-lineage leakage; correction, supersession and child-lineage tests pass.
4. Shadow-mode advice adds no provider/model calls and preserves the current tool behavior.
5. No prompt-cache-breaking system-prompt mutation; model-visible added metadata stays within a small predeclared allowance.
6. Decision remains advisory-only unless the corpus contains enough positive and negative examples to test the intended gate. Passing finite fixtures is a safety gate, not proof of correctness for arbitrary language.

## 13. Controlled live evaluation plan (not run)

Run three paired arms with the same `openai-codex` / `gpt-6-luna`, credentials, dataset bytes/hash, fixtures, answer settings, context budget (800), toolset, max iterations, deadline, scoring version, and isolated databases:

1. Original Hermes baseline.
2. Current Hermes + memd (reliable Phase 2 runner, existing retrieval behavior).
3. Optimized Hermes + memd (only after offline acceptance; one design change at a time).

Use a new run ID and output directory; retain every raw row, worker attempt, provider receipt, memory trace, snapshot manifest, lineage ID and DB identity. Keep the old raw baseline and Phase 1 artifacts immutable. Run order should be balanced/alternated. Confirm each corresponding lineage and fixture identity before treating rows as paired. If a question times out, mark usage unknown unless a complete receipt exists; do not impute zero. Report incomplete runs separately and do not compare an aggregate with missing usage as complete.

Report accuracy/completion; provider model calls; memory calls/actions; total provider tokens; input/cached/uncached/output separately; tokens per correct answer; latency; timeout rate; tool-result local size; retrieval IDs and result counts; freshness/correction/conflict/provenance correctness; lineages, child IDs, snapshot hashes/revisions; and missing-receipt count. Publish v3 scoring unchanged and any future scorer version separately. The primary claim should be paired token reduction with accuracy non-inferiority and complete lineage/usage coverage, not just fewer tool calls.

## 14. Incremental implementation plan

1. **Instrument only (low risk):** align event traces with pre-call snapshot hash, selected IDs, lineage and revision status; retain safe query fingerprints and IDs; keep raw query/content logging disabled. Use shadow advice to measure how often it would classify candidates. Do not change model prompt/tool behavior.
2. **Add Rust scope revisions (medium risk):** DB incarnation plus per `(namespace, access_scope, agent_id)` generation; transactional increments for insert/upsert/update/delete/correction/supersession/CAS; read and batch APIs. Test independent scopes, both namespaces, concurrent daemon clients, restart, migration, delete, correction, expiry semantics, and backup/replacement identity.
3. **Persist snapshot revision manifest (medium risk):** add optional versioned fields to SessionDB snapshot row/receipt; snapshot build validates revisions across selection, stores hashes and selected IDs; old snapshots remain valid but are `unknown` for freshness and cannot enter a suppression path. Child compression and resume retain the proper session-keyed manifest.
4. **Build Python shadow adviser (medium risk):** question markers + exact coverage candidate matching; output internal reason codes only. Tool schema and prompt content unchanged. Collect offline metrics and decision costs.
5. **Improve compact fact representation (medium risk):** stable IDs, explicit current/historical status only when supported by Rust metadata, terse provenance; preserve budget at 800. Validate reading/recall and prompt-cache stability.
6. **Evaluate narrow gate (high risk; separate approval):** only if shadow suite meets zero false-positive gates. Pre-request tool availability is narrowed for exact covered stable facts; all uncertain cases retain tool. Canary in a new live run, separate artifact, immediate kill switch. No interception answer synthesis.
7. **Result packaging (optional):** only after result-size traces show a meaningful provider-input share and conflict/provenance tests pass. Tune formatting; do not use Rust latency as the success metric.

## 15. Decision matrix and open questions

| Option | Expected token savings | Accuracy risk | Implementation complexity | RAM overhead | CPU overhead | IPC overhead | Maintainability |
|---|---|---|---|---|---|---|---|
| A. Per-scope generation + manifest | Indirect; enables safe candidates, no savings alone | Low if fail-open; revision is not proof of sufficiency | Medium Rust migration + bridge/SessionDB metadata | Tiny persistent rows; no growing process cache | Tiny counter update/read | One small batched read per snapshot/turn, piggybackable | Good; scope maps to existing retrieval filters |
| B. Advisory-only decision layer | Uncertain; likely modest, no hard guarantee | Very low; no blocking | Low/medium Python orchestration and evaluation | Negligible O(question + 800-token snapshot) transient | Small string/marker scan | None beyond optional batched revision check | Good if isolated and provider-optional |
| B. Narrow pre-request hard gate | One continuation per correctly gated case; sample range ~15k–22k provider tokens each | High consequence of false positive; finite corpus can't prove NLP safety | High: request schema selection, cache/lineage edge cases, acceptance suite | Small transient map | Small to moderate matcher cost | Revision read needed | More brittle; keep isolated and opt-in |
| C. Better 800-token fact selection/format | Potentially reduces some calls when facts are omitted/unclear; no direct token guarantee | Medium if ranking or compression hides contradictions/provenance | Medium | Negligible | Small ranking/format work | Existing snapshot retrieval only | Moderate; ranking behavior needs ongoing corpus checks |
| D. Result compression/progressive retrieval | Result estimate about 5.3k tokens across changed Phase 1 cases; actual provider savings unknown | Medium/high if conflicts, dates or source refs are removed; progressive mode may add calls | Low/medium | Negligible | Small | Existing recall; progressive may add one | Good if result schema remains explicit |
| D. Query result cache | No demonstrated provider-call savings; can save Rust work only | Staleness risk without revision key | Medium | Bounded cache required | Low lookup/high invalidation | None on cache hit | Moderate; invalidation correctness burden |

Unresolved questions:

- Can a deterministic matcher map natural-language questions to snapshot facts with zero false-positive suppression on a materially broader corpus? Existing benchmark examples are not enough to establish this.
- Should topic/record-level revisions ever be introduced, or will scope revisions be sufficiently selective? Start with scope; measure mismatch frequency before adding finer granularity.
- Can initial-context candidates and both namespace revisions be read in one coherent Rust request without holding transactions across embedding inference? A batch endpoint design should resolve this before implementation.
- Does the system need external-world freshness (which a memd generation cannot provide), or only freshness relative to persisted memory? Current/latest wording should not be suppressed either way.
- What is the actual pricing impact of cached provider input for this account/model? The report counts cached tokens in provider token totals but does not infer dollar cost.
- Can structured fact keys be added by existing deterministic extraction without an additional model call or reduced memory accuracy? This needs a fixture-backed proposal before expanding the record schema.

## 16. Recommended decision

Proceed with a **hybrid evidence manifest plus advisory-first orchestration design**: Rust owns atomic scope revisions; Python binds both revisions to the immutable lineage snapshot and computes conservative evidence advice; the agent keeps the memory tool available while this is evaluated. Improve snapshot fact clarity within the same 800-token cap. Keep result formatting and query caching as secondary work because the measured continuation cost dominates the estimated retrieval-result text.

Do **not** immediately ship a deterministic hard retrieval gate. Consider it only for exact, stable, single-fact cases after the offline false-positive criteria pass and after the memory-write race is addressed. If high-precision natural-language coverage cannot be demonstrated, retain advisory-only behavior and improve the evidence representation/instructions. This preserves current retrieval as the fallback and does not add another model call.

No Phase 3 production implementation, Rust change, retrieval behavior change, benchmark rerun, or provider call was made for this design.
