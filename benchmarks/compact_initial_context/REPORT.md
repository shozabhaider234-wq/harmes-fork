# Compact initial context benchmark

Run on **2026-11-20 (Asia/Karachi)** with `openai-codex`, `gpt-6-luna`, existing Codex OAuth, and the deterministic 100-record Rust memory fixture. No API key or alternate model was used. The old and new variants used the same two task prompts, tool configuration, and dataset. Each task ran once in an isolated profile. Raw receipts are in `results/legacy-context-20261119T203636Z-d1d47432/summary.json` and `results/compact-context-20261119T203445Z-b0e42e20/summary.json` (UTC run ids).

## Commands

```powershell
& E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks/compact_initial_context/run_provider_pilot.py --variant legacy
& E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks/compact_initial_context/run_provider_pilot.py --variant compact
```

The `legacy` variant selects the existing Rust provider with compact mode omitted, so built-in MEMORY/USER snapshots remain in the prompt. The `compact` variant enables `memory.compact_initial_context` with an 800-token budget. Each run executes `arithmetic-v1` and `implicit-recall-v1`; each worker is allowed its normal tool loop. Both tasks produced two provider calls and one memory-tool call per session.

## Results

Totals below sum the two task runs. Provider usage and cached input are provider-reported. Uncached input is derived as input minus cached. System prompt, legacy snapshot, and compact snapshot counts are local estimates, not provider measurements.

| Metric | Previous architecture (legacy) | New architecture (compact) | Difference |
|---|---:|---:|---:|
| System-prompt tokens | 31,190 estimated | 27,646 estimated | -3,544 (-11.36%) |
| Frozen memory/profile tokens | 4,724 estimated | 0 | -4,724 |
| Compact initial context tokens | 0 | 1,478 estimated (two lineages, 739 each) | +1,478 |
| Dynamic retrieval tokens | unavailable | unavailable | unavailable |
| Total input tokens | 62,980 reported | 59,288 reported | -3,692 (-5.86%) |
| Cached input tokens | 30,720 reported | 28,928 reported | -1,792 |
| Uncached input tokens | 32,260 derived | 30,360 derived | -1,900 |
| Output tokens | 207 reported | 159 reported | -48 |
| Context-generation overhead | 0 extra model calls | 0 extra model calls | 0 |
| Total usage/cost | 63,187 provider tokens; cost unavailable | 59,447 provider tokens; cost unavailable | -3,740 tokens; cost unavailable |

Input reduction = `(62,980 - 59,288) / 62,980 * 100 = 5.86%`.

System prompt reduction = `(31,190 - 27,646) / 31,190 * 100 = 11.36%`.

Each task used four calls across the compared variants. The arithmetic answer was correct in both variants. The implicit historical-recall answer was incorrect in both variants, so this run shows no measured quality regression or improvement for that task. Both variants made one `memd_memory` call per session. The compact mode did not add an LLM context-generation call.

The 1,478-token compact-context number is an aggregate across two separate session lineages, not one snapshot. Both raw receipts record a single snapshot at 739 estimated tokens against an 800-token budget. The new diagnostics record the snapshot hash as its ID, lineage ID, exact budget/count method, selected count, truncation, and budget check. The compact-mode initializer performs six Rust retrieval requests per new session (three fixed queries over the memory and user namespaces), twelve total in this two-session pilot. The legacy variant performs none for initial prompt construction. The measured one `memd_memory` call per session is separate task-specific retrieval. Retrieval latency for initial-context formation was not separately timed.

## Cache and measurement limits

The provider reported nonzero cached input in each two-call task run: 30,720 tokens legacy and 28,928 compact. Cached-token share was approximately 48.8% in both variants. This supports that a reusable prefix was present during the tool loop, but it does not prove a hit on every call or establish a cache-cost reduction. Hermes' initial context remains byte-stable per session id; dynamic retrieval stays in tool results.

Token counts for the complete system prompt and snapshots use the existing rough estimator/ContextBuilder receipt. No active `gpt-6-luna` tokenizer was available to Hermes here. Dynamic retrieval body token counts were not captured, and Codex OAuth did not expose reliable dollar billing in the receipts. The run covers new-session prompt construction, consecutive tool-loop requests, and explicit memory retrieval. It does not exercise memory writes, compaction, lineage rotation, or resume; those lifecycle events are covered only by code-path inspection and unit-level persistence/idempotency checks. Therefore the table is a controlled two-task token comparison, not the full requested lifecycle benchmark.

The Rust bridge's existing pre-compress hook is a checkpoint/context hook, not a general transcript-to-memory extractor. The follow-up adds an opt-in-by-default deterministic extraction hook for explicitly labeled user statements at published child-lineage boundaries; it uses no model call. The live pilot above predates that hook and does not include memory writes, compaction, rotation, or resume. A multi-lineage live comparison including extraction remains unmeasured because this harness does not drive a compaction and resume cycle; the historical provider usage cannot be reused as though it covered those events.

## Follow-up provider run (2026-11-20)

Command:

```powershell
& E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks/compact_initial_context/run_provider_pilot.py --variant compact
```

Provider/model/auth were still `openai-codex`, `gpt-6-luna`, existing Codex OAuth, with the same 100-record synthetic fixture and two task IDs. Raw output is in `results/compact-context-20261120T023832Z-6c0c62fc/summary.json` and its per-task receipts.

| Task | Result | Provider input | Cached | Uncached (derived) | Output | Calls | Dynamic memory calls |
|---|---|---:|---:|---:|---:|---:|---:|
| arithmetic-v1 | Correct | 134,922 | 118,400 | 16,522 | 475 | 9 | 8 |
| implicit-recall-v1 | Incomplete: Codex endpoint connection error after retries | unavailable | unavailable | unavailable | unavailable | 1 attempt, usage unavailable | 0 |

Both lineages persisted one 739-token compact snapshot (rough local estimate), budget 800, 8 selected records, and `budget_respected=true`. The request-time system prompt estimate was 13,823 tokens. No compaction, lineage rotation, resume, memory write, or extraction occurred in this provider harness. The arithmetic task made many more tool/provider calls than the prior pilot; the second task did not receive a provider response. Therefore this is a raw follow-up receipt, **not a controlled before/after result**, and its 134,922 input tokens must not be compared against the earlier two-call pilot as an architectural delta. Cached tokens are actual provider-reported usage for the completed arithmetic task; they do not establish a cost reduction. Dollar billing and dynamic retrieval token totals were unavailable.

The extractor itself is deterministic and records candidate count, scanned input characters (capped at 12,000), elapsed time, and zero model calls/output tokens in its state DB receipt. No extraction costs are included in the provider totals above because the tested workload never crossed a compression boundary.

### Follow-up verification and memory quality

The deterministic lifecycle fixture verifies that a labeled user decision is stored once, Lineage A's bytes stay fixed after the write, Lineage B can include it, and resuming A restores the original bytes. It also verifies tool/assistant text and credential-like content are not extracted. The fixture uses a fake provider adapter; it does not claim a live Rust-daemon extraction receipt. The existing two-task pilot's historical-recall check was wrong in both architectures. In the follow-up live run, the historical-recall task never got a response (Codex endpoint connection error after retries), so no quality conclusion is available from it.

Commands completed after the code changes:

```powershell
scripts/run_tests.sh tests/agent/test_compact_initial_context.py
scripts/run_tests.sh tests/hermes_state/test_compression_lineage_guard.py
```

Results: 12 passed and 19 passed, respectively. Python compilation of changed modules and `rtk proxy git diff --check` also passed. A run of `tests/agent/test_compression_boundary_hook.py` did not complete within the working window and was interrupted; its pass status is not claimed.
