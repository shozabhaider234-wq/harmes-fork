# Benchmark report: upstream Hermes versus Harmes + memd

## A. Executive summary

Two fully measured 100-record task pairs are now available, with real provider usage, process working sets, end-to-end times, and correctness retained independently. A was incorrect in one pair and correct in the other; B was correct in both. A new A-then-B pair recorded both source revisions and dirty state. No three-repetition baseline was completed: the usage budget was unavailable, so only one additional matched pair was run, as instructed. Existing successful and failed outcomes remain in the unconditional results.

### Repeatability baseline and memory-system diagnostics (2026-11-18)

The two measured pairs are `ab-single-20261118T014850Z-4c137fa6` (B then A, from the preceding benchmark turn) and `ab-single-20261118T024012Z-cc66e17f` (new A then B pair). Both used fresh synthetic-only 100-record profiles, the Borealis exact-memory task, `openai-codex`, `gpt-6-luna`, and the same 50 ms Windows working-set sampler. The first receipt predates source-state recording; the new receipt records A at `f42f579cf8bac4918ac9599bece71618afadd846` with a clean tree and B at `76f29c4bfe8e8fd17e832a074afd1578ad0fcdd3` with a dirty tree (17 changed paths at run time). Treat these as two observed runs, not a controlled three-repetition study.

#### Unconditional performance (incorrect answers retained)

Median and observed range are across both successfully executed pairs (`n=2` per configuration). Percent change is `(B-A)/A × 100` on medians. The sampled support-process mix varied between runs, so RAM percentages describe this sampler’s captured process trees, not total machine RAM.

| Metric | Original Hermes A, median (range) | Harmes + memd B, median (range) | B vs A |
|---|---:|---:|---:|
| Accuracy | 50% (0–1 correct per run) | 100% (1 correct per run) | +50 percentage points |
| Provider calls | 1 (1–1) | 2 (2–2) | +100.0% |
| Total provider tokens | 17,303 (17,300–17,306) | 35,324 (35,323–35,325) | +104.15% |
| Total input tokens, cache included | 17,288 (17,288–17,288) | 35,269 (35,267–35,271) | +104.01% |
| Uncached input tokens | 17,288 (17,288–17,288) | 17,989 (17,987–17,991) | +4.05% |
| Cached input tokens | 0 (0–0) | 17,280 (17,280–17,280) | +17,280 tokens |
| Output tokens | 15 (12–18) | 55 (54–56) | +266.67% |
| Peak combined sampled working set | 208,533,504 B (203,898,880–213,168,128) | 353,167,360 B (349,470,720–356,864,000) | +69.36% |
| Idle combined sampled working set | 183,838,720 B (164,446,208–203,231,232) | 302,284,800 B (296,452,096–308,117,504) | +64.43% |
| Post-task combined sampled working set | 203,980,800 B (203,517,952–204,443,648) | 349,493,248 B (349,061,120–349,925,376) | +71.34% |
| End-to-end task time | 15,337.064 ms (13,759.335–16,914.792) | 18,054.248 ms (16,175.796–19,932.701) | +17.72% |
| Conversation time | 5,084.098 ms (4,843.021–5,325.176) | 8,148.471 ms (7,686.213–8,610.729) | +60.27% |

Accuracy counts are A **1/2** and B **2/2**. The first pair’s wrong A answer is retained as a valid execution. Correctness-qualified counts are A `n=1`, B `n=2`; only the second pair had both answers correct. That one matched correct pair measured 17,300 vs 35,323 total tokens (**+104.18%**), 213,168,128 vs 356,864,000 B peak bytes (**+67.42%**), and 16,914.792 vs 19,932.701 ms (**+17.84%**). These are single-pair figures, not significance-tested results. The earlier all-correct A/B attempt from Nov 17 lacks the requested complete measurements and is not included in the performance sample.

#### A correctness failure investigation

The first pair’s A worker exited normally after one provider call but answered, “I can’t retrieve stored memory through the available tools in this session.” The next A run answered correctly. In the failing run, the sanitized diagnostic confirmed that the expected synthetic fact was in the assembled native-memory block, but that older receipt did not capture the final Responses request. In the new request-boundary-observed A run, the expected fact was present in the final `instructions` field. The native memory block was 15,273 characters (about 3,890 rough tokens using chars/4) and final instructions were 67,730 characters (about 16,933 rough tokens using chars/4). On the failing run, A had the `memory` toolset enabled, no disabled toolsets, and zero memory-tool calls. Thus missing data and a disabled memory tool are ruled out; exact final-request presence for the failing call remains unverified.

The benchmark task text explicitly said to retrieve through the normal memory path “if one is available.” That wording may have primed a tool-centric interpretation, and the refusal mentions tools, but the receipts do not prove why the model ignored the fact already in its instructions. The different answers under the same task setup are consistent with model response variation. The most supported diagnosis is that the failing call ignored available context and returned a generic refusal; a causal prompt effect remains unverified.

The new request observer saved no prompt text. It recorded that A’s final `instructions` contained the expected fact. For B, both final calls had the same 67,662-character `instructions`, and both contained the expected fact. The repeated instructions confirm that the base context was resent after the tool result. The captured section labels included `Project Context`, `AGENTS.md`, and `Hermes Agent - Development Guide`; only overall instructions length and native-memory block length were retained, so per-section sizes cannot be reconstructed. The agent-side surface listed `memory` for A and `memd_memory` plus `memory` for B, with no disabled toolsets. The SDK-boundary observer did not extract a tool-schema name list, so wire-schema count/size remains unavailable; the request builder source passes enabled tool definitions to the Responses transport.

#### B per-call token overhead

Raw provider fields were captured at `turn_response_check.record_response_usage(response.usage)` and reconciled for every call. Cached input remains provider-reported token consumption; no monetary cost is inferred.

| Pair | B call | Input | Cached | Uncached | Output | Total | Duration | Sequence evidence |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| First pair | 1 | 17,437 | 0 | 17,437 | 35 | 17,472 | 3,835.723 ms | Before any memory-tool result |
| First pair | 2 | 17,834 | 17,280 | 554 | 19 | 17,853 | 1,958.426 ms | One memd call and result observed |
| New pair | 1 | 17,437 | 0 | 17,437 | 36 | 17,473 | 3,059.659 ms | Before any memory-tool result |
| New pair | 2 | 17,830 | 17,280 | 550 | 20 | 17,850 | 2,622.578 ms | One memd call and result observed |

The first call is the model’s tool-routing step: it precedes the memory result, and the subsequent call follows one agent-requested retrieval. The first response’s small output and tool-flow evidence support that interpretation. The second call resends the same 67,662-character instructions; 17,280 input tokens are cached, while only 550–554 are uncached on that call. The exact memory-only share of those uncached tokens is not observable. B selected 3 of 10 retrieved records, including `pilot-exact`, with a 300-token rough ContextBuilder package; meanwhile its inherited Rust-backed native store also placed the full 100-record memory block into the system instructions. Therefore retrieval was additive to full memory injection, not a replacement for it. The ContextBuilder package is small, but it does not offset the extra call’s roughly 17,850 reported total tokens.

The two observed A/B pairs consumed about 105,000 provider-reported tokens in total. A third pair is projected at roughly 52,600 tokens using the existing receipts. The available usage budget could not be queried, so the remaining pair was not launched.

#### Process memory and Rust daemon scaling

The A/B sampler reports each agent worker, descendants/support processes, and B’s explicitly included `memd.exe`, deduplicating PIDs. Agent workers peaked around 4.7 MB. The live B daemon peaked at 142,856,192–143,044,608 B. The largest supporting Python process reached about 199–203 MB, making support Python and the daemon the largest observed components. `python.exe` support roles are not classified more narrowly; no provider executable was observed. These measurements are the sampled task process tree plus memd, not whole-machine RAM.

Token-free core-daemon results use the real Rust daemon and SQLite database. The 100/1,000/10,000 records were inserted through the daemon’s real per-record `store` RPC, then recalled using the provider’s real scopes and ContextBuilder. This intentionally separates core-daemon scaling from provider ingestion: `MemdMemoryProvider.ingest_memory` uses native whole-inventory compare/exchange and failed when its request exceeded the protocol’s 1 MiB limit. Its isolated database had 488 committed rows; the next write returned `request_too_large`. The direct-RPC measurements do not erase that integration limit.

| Core-daemon state | Records | Daemon working set | DB file | WAL file | Ingestion time | Retrieval / selection |
|---|---:|---:|---:|---:|---:|---|
| Empty after startup | 0 | 136,568,832 B | 4,096 B | 78,312 B | Startup 450.547 ms | — |
| After insertion | 100 | 140,644,352 B before recall; 140,972,032 B after | 1,748,992 B | 4,169,472 B | 946.816 ms | 1,105.892 ms; 10 selected; 630 rough tokens; fact present |
| After insertion | 1,000 | 142,974,976 B before recall; 143,138,816 B after | 3,502,080 B | 4,198,312 B | 12,803.490 ms for records 101–1,000 | 756.076 ms; 10 selected; 630 rough tokens; fact present |
| After insertion | 10,000 | 143,745,024 B before recall; measured peak 143,859,712 B | 34,693,120 B | 5,343,672 B | 151,495.038 ms for records 1,001–10,000 | Initial default-timeout call timed out; a 120-second client probe succeeded in 21,210.192 ms, then ContextBuilder took 867.227 ms; 10 selected, 634 rough tokens, target fact present |

SQLite page size was 4,096 B (19 pages empty, 453 at 100, 867 at 1,000, and 8,495 at 10,000). The 10,000-record database was 34.7 MB plus 5.3 MB WAL, while daemon RSS grew about 7.3 MB above the empty post-start state. This shows the daemon’s resident footprint stayed nearly flat at these measured points while on-disk index storage grew. SQLite cache bytes and separate embedding-runtime/index contributions are not exposed by this process-level measurement; no component attribution is claimed. The normal provider recall timed out at 10,000 under its configured pipe timeout. A separate bounded probe with a 120-second client timeout completed; its latency is not directly comparable to the default-timeout 100/1,000 calls.

The native A writer accepted the 1,000-record prefix at 109,997 characters, under its configured 200,000-character limit. A’s 10,000-record prefix is 1,099,997 characters and cannot be seeded without bypassing that native limit. The B provider’s compare/exchange write path stopped at 488 records; the Rust daemon core itself stored and searched 10,000 through direct RPC. There is no fully matched A-vs-B 1,000/10,000 memory-architecture result.

#### Pre-call retrieval design (proposal only)

Conceptual B2 is `user turn → scoped memd recall → ContextBuilder → one model call`, with the existing `memd_memory` tool left available for follow-up detail. The likely insertion seam is per-turn request assembly immediately before `_build_api_kwargs` in `agent/turn_api_request.py`; it should use the active provider’s scoped `recall` and the current user turn, not add a model call. A disabled-by-default config flag such as `memory.auto_retrieve_before_call: false` can gate the experiment.

To preserve prompt caching, B2 should not change stable system instructions on every turn. Inject only the selected, clearly labeled untrusted-memory package into that turn’s current user request, and avoid persisting the augmentation into conversation history. Use the existing provider namespace/access scope and ContextBuilder token budget; skip empty or low-utility results, and keep an explicit memory tool for additional requests. Retrieve once per new user turn, not once per tool loop or retry. For subagents, retain the provider’s current subagent scope/authorization behavior and default automatic retrieval off until its read-only contract is validated. B2 must also suppress B1’s full Rust-backed native memory prompt block for the opted-in provider path, or it will keep sending all stored records plus the selected package.

Projected benefit, not a measurement: B2 could remove B1’s second model call (about 17,850 reported tokens in these runs) and replace the all-record prompt block with a selected package. The 100-record retrieval/format path measured about 28–38 ms plus 2.1–2.3 ms formatting, while the 10,000-record probe took about 21.2 s. Relevance gating and scaling need measurement before enabling the design. No production feature was implemented or enabled.

#### Evidence-based Team A priorities

1. Prototype B2 behind a disabled config flag, first removing duplicate full-memory injection for that path and retaining tool fallback. Measure correctness and per-call tokens before adopting it.
2. Replace the provider’s whole-inventory 1 MiB compare/exchange write with a bounded atomic delta/batch operation; the current path demonstrably could not ingest past 488 records in this workload.
3. Investigate 10,000-record retrieval latency and the default pipe timeout before treating that scale as interactive; the extended-timeout read succeeded but took about 21 s.
4. Keep the daemon warm only where its persistent 136–144 MB measured process footprint is acceptable; no individual memory component has been isolated.
5. Reduce oversized common project instructions in a separate controlled prompt-context experiment. They occupied about 67.7k characters (about 16.9k rough chars/4 tokens) in both architectures and dominated the initial request, but they are not a memd-specific cost.

No significance claim is made from `n=2`. A third matched pair remains unmeasured.

### Historical 100-record live attempt (superseded by the complete pair above)

Raw receipt: `results/raw/ab-single-20261118T014850Z-4c137fa6/ab-result.json`. It used fresh isolated synthetic profiles, the same `openai-codex` provider and `gpt-6-luna` model, and one question per side. Both workers started and exited with status 0; no automatic retry occurred.

| Metric | Original Hermes (A) | Harmes + memd (B) | B vs A |
|---|---:|---:|---:|
| Answer | “I can’t retrieve stored memory through the available tools in this session.” | “Stable code: 731904; Deployment zone: sector-amber-4” | — |
| Correct | No | Yes | Mismatch |
| Provider calls | 1 | 2 | +100.0% |
| Provider input tokens (cached included) | 17,288 | 35,271 | +104.0% |
| Cached input tokens | 0 | 17,280 | — |
| Uncached input tokens | 17,288 | 17,991 | +4.1% |
| Output tokens | 18 | 54 | +200.0% |
| Provider total tokens | 17,306 | 35,325 | +104.1% |
| Agent worker peak working set | 4,698,112 B | 4,702,208 B | +0.1% |
| Supporting processes peak working set | 199,200,768 B | 344,768,512 B | +73.1% |
| Combined sampled peak working set | 203,898,880 B | 349,470,720 B | +71.4% |
| Idle combined working set | 203,231,232 B | 296,452,096 B | +45.9% |
| Post-task combined working set | 203,517,952 B | 349,061,120 B | +71.5% |
| End-to-end duration | 13,759.335 ms | 16,175.796 ms | +17.6% |
| Sampling interval | 50 ms | 50 ms | Same method |

The sampler used Windows process working set (`psutil` RSS), deduplicated process IDs across the descendant tree and explicit support PIDs, and persisted receipts before final report assembly. B's peak includes the Rust `memd.exe` daemon at 142,856,192 B (about 136.2 MiB), plus the agent worker and other sampled support descendants. The largest A support process was `python.exe`; B's sampled support set included `python.exe` and `memd.exe`. No `codex.exe` process was observed, so a separate provider-process working set is unavailable. Names and roles are recorded; no command-line arguments are recorded. Percentages describe this one measured run, not a correctness-adjusted speed or resource win.

### Historical token analysis (superseded by per-call receipts above)

Raw provider fields came from `turn_response_check.record_response_usage(response.usage)` through the Codex Responses provider. For each call, the original numeric field names were `input_tokens`, `input_tokens_details.cached_tokens`, `output_tokens`, `output_tokens_details.reasoning_tokens`, and `total_tokens`; the table shows their captured values. The per-call receipts reconciled to each run's reported total.

| System / call | Timing relative to memory | Input | Cached input | Uncached input | Output | Total | Duration |
|---|---|---:|---:|---:|---:|---:|---:|
| A / 1 | Native MEMORY.md already loaded; no memory tool call | 17,288 | 0 | 17,288 | 18 | 17,306 | 2,931.118 ms |
| B / 1 | Before retrieval; no memory tool result yet | 17,437 | 0 | 17,437 | 35 | 17,472 | 3,835.723 ms |
| B / 2 | After one memd retrieval and tool result | 17,834 | 17,280 | 554 | 19 | 17,853 | 1,958.426 ms |

B's second call repeated a 17,280-token cached input prefix. This is still provider-reported token consumption; it must not be treated as zero-cost. Compared with A, B used 18,019 more total tokens, while its uncached input was only 703 tokens higher. Thus the measured call/prefix repetition, rather than a large uncached memory payload, accounts for most of the total-token gap. B's extra model call followed an agent-requested memd memory tool call: the first call recorded zero memory tool calls, and the second recorded one call and its result. B retrieved 10 records, selected 3 including the target record, and formatted a 957-character result. The selected package's rough estimate was 300 tokens; that is not a provider-measured token count. The 554 uncached tokens on call 2 combine all changed conversation/tool-result content, so the exact memory-only contribution cannot be isolated. The receipts establish repeated cached context, but do not expose a safe component-level split of system prompt, tool definitions, prior conversation, and memory result.

No cost estimate is included: pricing was not verified. Raw provider usage fields are verified; cache-write usage was not exposed. The receipts contain no raw prompt or private transcript.

### Earlier memory-size feasibility (token-free; superseded by daemon scaling results above)

The deterministic generator dataset is a prefix set with target facts at IDs `synthetic-00007`, `synthetic-00099`, `synthetic-00999`, and `synthetic-09999`. Its expected native content size, including entry delimiters, is 10,997 characters for 100 records, 109,997 for 1,000, and 1,099,997 for 10,000. The benchmark profiles use a 200,000-character native memory write limit. The native A seeder did successfully write all 1,000 records (109,997-character `MEMORY.md`, zero provider calls). The B token-free seed was interrupted before completion: the read-only database inspection found 470 records, so full 1,000-record B feasibility is not verified. An earlier feasibility harness invocation accidentally used the fixed 100-record pilot dataset and is excluded; its raw artifact is preserved. The 10,000-record prefix is over five times A's native write limit (about 275,000 rough chars/4 tokens for memory text alone), so it is not a valid matched ingest without changing the baseline. B's retrieval context is separately configured at 1,200 tokens, but full 10,000-record ingestion was not run. These are feasibility checks, not live scaling measurements.

The 1,000-record live gate was not met because the 100-record A answer was incorrect. No 1,000- or 10,000-record model calls were made, and no 10,000-record ingestion was attempted. The B token-free 1,000-record feasibility process did not complete, so no matched 1,000-record measurement is available. No crossover or memory-size efficiency conclusion is supported. The 100-record live attempt used a separate 100-record synthetic task fixture; the scaling feasibility sizes above use the deterministic prefix generator dataset.

### Earlier limitations note (superseded by current limitations at end of report)

- The repaired assembler passed its deterministic Windows worker fixture: idle, peak, post-task, end-to-end, and per-process measurements survived worker exit and remained available after synthetic report assembly failure. The fixture also found child and explicit support processes and persisted deduplicated process-role receipts.
- The actual 100-record pair's metrics are measured and preserved, but A's wrong answer means no correctness-matched performance claim belongs in `results/summary.csv`. Its previous valid B-only rows remain unchanged.
- The 1,000-record B feasibility attempt left a partial synthetic database with 470 rows before the process ended; its incomplete artifact is not presented as a successful ingestion result. The earlier misconfigured 100-record feasibility attempt is also excluded. No model calls were made in either feasibility attempt.
- A broad cleanup command targeting every `memd.exe` process was rejected by automatic review because it could stop unrelated services. No process was terminated, and whether the interrupted feasibility daemon remains active was not verified.
- Selective retrieval did not offset the additional call's provider token total in this run. It is not possible to attribute the 554 uncached tokens wholly to the selected memory package.
- Total sampled RAM was higher for B in this run; the B daemon itself contributed about 136.2 MiB at peak. The large support-process baseline also dominates both totals. One run does not establish stable architecture-wide RAM behavior.
- The likely bottleneck in this observation is model interaction and repeated context, not retrieval latency (B retrieval was 27.529 ms). This is a single-run observation, not a general scaling conclusion.
- Recommended follow-up: diagnose A's refusal through a separate correctness investigation before any further live benchmark; then, only with a valid 100-record pair, consider a token-free seeded 1,000-record A/B feasibility run and live pair. No production memory code was changed for this benchmark.

### Earlier follow-up attempt (stopped after B; superseded by the complete pair above)

- Upstream HEAD and both read-only OAuth checks passed before launch. The runner used fresh isolated 100-record profiles, ran B before A to reverse the prior order, and was configured to stop before A if B failed a validity gate.
- B used `openai-codex` / `gpt-6-luna`, invoked `memd_memory`, retrieved 10 records, selected 3 including `pilot-exact`, delivered the formatted result through normal tool flow, and passed the unchanged answer checker.
- The failure was raw-usage capture: the observer was listening for Codex app-server notifications and saw zero. The isolated profile had no API-mode override; the source resolver maps `openai-codex` to `codex_responses` by default. That route accounts at `turn_response_check.record_response_usage(response.usage)`, not the app-server notification path. The response hook is now attached. This is a source/config diagnosis; the active `api_mode` was not recorded by the just-completed worker.
- B's normalized Hermes receipt reported 35,293 input tokens (cache read 0), 55 output, total 35,348, and 2 API calls. These are internally reconciled normalized counters only; no raw provider usage fields or per-call token figures were captured. Reasoning was 0 in the normalized receipt; provider raw reasoning is unavailable.
- The repaired sampler captured B end-to-end time of 14,979.1 ms, idle/peak/post-task combined working sets of 294,838,272 / 348,766,208 / 348,336,128 bytes, and 242 samples at 50 ms. Peak worker working set was 4,694,016 bytes; peak supporting-process working set was 344,072,192 bytes, including memd and the Codex process tree. The worker exited normally and both measurement handshakes completed.
- API calls: B reported 2. This fits the tool-mediated retrieval flow (model request, memory tool, follow-up answer), but per-call usage/order metadata was absent, so that explanation is not confirmed by this run.
- Deterministic validation after the capture fix: 10 observer tests and 1 synthetic process/receipt integration test passed; the benchmark scripts compiled. The synthetic receipt is test-only and is not part of benchmark results.
- A was not launched, and no retry or additional model call was made. Receipt: `results/raw/real-pilot-20261117T191700Z-7d9e8815/validity-summary.json`; detailed B artifacts: `results/raw/real-pilot-20261117T191700Z-7d9e8815/matched-pair/B-exact-rep1/`.
- The response-boundary observer now has deterministic tests, but it has not been live-validated. This pair is incomplete and excluded from comparisons.

### Historical B-only live verification (2026-11-17; excluded from current pair)

- Result: **pass** for worker startup, `openai-codex` / `gpt-6-luna`, memd connection, `memd_memory(action="recall")`, source retrieval, context selection, normal tool-result delivery, answer correctness, canonical token accounting, elapsed time, and sampled process working set.
- Expected record `pilot-exact` was returned from the main namespace (10 hits); the `:user` namespace returned 0. Aggregated total: 10. The expected record survived selection (3 selected; 300 padded rough-estimate tokens) and its requested facts appeared in the formatted tool result returned through normal tool flow.
- Usage: 17,986 uncached input + 17,280 cached input = 35,266 prompt tokens; 55 output tokens; 0 separately reported reasoning tokens; 35,321 provider-reported total; 2 API calls. The total reconciles without adding reasoning a second time. Original Codex app-server usage field names were not retained by the observer; canonical Hermes counters and values are retained, so direct raw-field auditing remains a limitation.
- The previous receipt's 17,280-token unexplained difference equals the newly observed cached-input count. This accounts for that earlier total mismatch. Only the memd context estimate (300 rough, padded tokens) is observable as a prompt component; other prompt component sizes are unavailable, so the high input total is not attributed to memd.
- Measurements: 13,012.7 ms task completion; 34.5 ms summed retrieval RPC time; 348,475,392-byte sampled worker-tree-plus-daemon peak; 142,573,568-byte post-task daemon working set. These are one-run measurements, not a comparison or whole-system RAM reading.
- Previous B incorrect-answer cause remains undetermined: sanitized receipts kept only the correctness boolean, and raw model/session content was not inspected. No answer key was changed.
- Sanitized receipt: `results/raw/b-only-verification-20261117.json`. The underlying run artifact is `results/raw/real-pilot-20261117T174334Z-e6f9ea0c/`.

### Earlier full pilot plan (historical)

- Use genuine upstream Hermes at `f42f579cf8bac4918ac9599bece71618afadd846` and modified Harmes at `76f29c4bfe8e8fd17e832a074afd1578ad0fcdd3`, retaining the documented working-tree benchmark changes.
- Seed the identical 100 synthetic records into fresh isolated A and B homes. Give each run a fresh session environment, with A's native memory and B's dedicated memd database/daemon. Use the same question set, `openai-codex`, and `gpt-6-luna`.
- Keep one warm-up per system out of measurements. For each measured repetition, alternate B→A then A→B, use the same task order within each pair, and record per-run token counters, process-tree/daemon RAM, completion time, and correctness. Do not count the earlier upstream warm-up as a matched repetition.
- The runner exposes a matched-pair mode and remains opt-in for the full suite. The output-pipe and shared process-sampling path are live-validated by the B run and synthetic fixture. The response-boundary raw-usage hook has deterministic coverage only; no new live run was made after adding it. Do not infer component prompt sizes or attribute total input usage to memd.

### First matched-pair attempt (incomplete; excluded from comparisons)

- Both workers used the requested commits, provider/model, exact task, and fresh isolated profiles; both answers passed the unchanged checker. A's native memory prompt block contained the expected synthetic facts. B invoked `memd_memory`, retrieved 10 records across two scopes, selected `pilot-exact`, and returned the expected facts through normal tool flow.
- Normalized Hermes usage receipts were available: A 17,288 input / 12 output / 17,300 total / 1 call; B 17,984 uncached + 17,280 cached input / 55 output / 35,319 total / 2 calls. Those receipts reconcile internally, but **the raw provider observer retained zero original usage snapshots**, so Stage 1 is not complete.
- A working-set receipt was persisted (idle 152,485,888 bytes; peak 204,312,576; post-task 203,915,264; 50 ms samples). B's worker wrote its safe diagnostic and usage files, but the parent did not persist B's RAM/timing result before hanging on worker output collection. The output-pipe fix has been added but not live-retested.
- The pair consumed 52,619 normalized tokens in total. The 30-task projection from this pair is about 789,285 tokens; 28 tasks would remain (about 736,666 tokens) at the same per-pair usage. This is a rough projection from one exact task, not a workload forecast. Execution stopped here; no other pilot tasks ran.
- Receipt: `results/raw/partial-matched-pair-20261117.json`. It is retained for diagnosis and excluded from `summary.csv` and all A/B percentage calculations.
- Existing raw task-prompt artifacts in this run directory were replaced with a redaction marker. The runner now passes the task text in memory instead of writing a prompt file into `results/raw/`.

## B. Earlier methodology notes (superseded by the measured section above)

- Upstream: genuine `NousResearch/hermes-agent`, commit `f42f579cf8bac4918ac9599bece71618afadd846` (local checkout clean).
- Modified fork source HEAD: `76f29c4bfe8e8fd17e832a074afd1578ad0fcdd3`; working tree contains pre-existing modifications and untracked artifacts. No files outside `benchmarks/hermes_vs_memd/` were changed by this benchmark task.
- Requested provider/model: `openai-codex` / `gpt-6-luna`; the successful B-only run reported both values and completed. The wrapper forced read-only Codex credential resolution and did not copy or print credentials.
- Dataset: 10,000 deterministic, non-sensitive synthetic facts, with 100 and 1,000 prefixes; see `dataset/`.
- Pilot procedure: token-free Rust daemon, named-pipe requests, real local MiniLM ONNX embedding runtime, and a fresh isolated SQLite database; 100 synthetic records and one exact query. Results appear below. Daemon working set is not whole-system/process-tree RAM.
- Repetitions: no A/B scenario repetitions; the component pilot used one run (100 ingestion observations and one retrieval observation), so it does not support tail-latency estimates.
- Host metadata: Windows-11-10.0.26200-SP0; CPU 12th Gen Intel(R) Core(TM) i5-1235U; N/A physical cores; 12 logical processors; 15.73 GiB installed RAM; Python 3.14.0; unavailable (rustc not on PATH). CPU model, logical processor count, Windows build, and installed RAM came from local registry/OS APIs; physical core count was unavailable.
- Environment setup receipt: isolated upstream and fork Python 3.14.0 environments were built under `benchmarks/hermes_vs_memd/envs/`; Rust was 1.97.1, though the user's normal PowerShell reported `rustc` absent from PATH. The preflight receipt is `results/raw/preflight-environment-20261117.json`.
- memd code configures SQLite WAL, synchronous FULL, foreign keys, a 5-second busy timeout, 4 MiB page cache (`cache_size=-4096`), mmap disabled, file-backed temp storage, and schema version 3. The embedding config is local `all-MiniLM-L6-v2` (384 dimensions, mean pooling) via ONNX, CPU inference bounded to two intra-op threads; runtime DLL version 1.31.1.20261023.4.41d4d61 was loaded from the repository bundle.
- Agent runner limitation: the user's normal PowerShell confirms Python 3.14.0 works. Its first `--host-info` attempt exposed an unnecessary hard dependency on `rustc` being on `PATH`; the runner now treats the compiler as optional because a prebuilt daemon can be run without it. The Python/Rust process checks made no model calls.
- The upstream environment was built at `benchmarks/hermes_vs_memd/envs/upstream-py3140` from the pinned baseline without modifying that checkout; its Python is 3.14.0. The fork has a separate Python 3.14.0 environment at `envs/fork-py3140`. Its generated `hermes.exe` fails before CLI startup because the managed launcher points to a missing Codex LocalCache runtime. The fork's supported `hermes_cli.oneshot.run_oneshot` module completed the B-only live task. The runner now supports a B-only warm-up and retains sanitized correctness/retrieval/usage receipts.
- A read-only Codex OAuth availability check returned `authenticated: true` for both source trees using hypothetical isolated profile paths under the supported `%LOCALAPPDATA%\hermes\profiles` namespace; that check created no profile and made no provider request. The subsequent warm-up created unique synthetic-only profile homes. No token was copied, printed, or refreshed. The preflight is recorded in `results/raw/preflight-environment-20261117.json`.
- Provider usage is verified for one B-only warm-up. Original Codex app-server field names were not captured, and concurrent-agent topology remains unverified.

### Implementation audit (repository evidence)

| Component | Status | Evidence / limits |
|---|---|---|
| Rust memd daemon and SQLite store | Implemented and exercised in the component pilot | Real daemon, fresh DB, and 100 records; one small pilot. |
| Python MemdClient / named pipe | Verified in one live Hermes session | Two retrieval RPCs completed through the named-pipe daemon. |
| Hermes memory provider | Verified in one live agent session | `memd_memory(action="recall")` ran and the expected synthetic memory was selected. |
| Hybrid/semantic retrieval | Implemented and exercised in the component pilot | Real local ONNX MiniLM embeddings and hybrid retrieval; one query hit expected ID in top 5. |
| Persistent memory and session storage | Verified for an isolated synthetic B profile | Dedicated SQLite DB held 100 seeded records; profile namespace and private scope matched. |
| ContextBuilder and token budgeting | Verified in one live recall | Three records selected within the budget; expected source selected; context estimate is padded rough text estimation, not provider-tokenized. |
| Memory extraction/ingestion | Partially implemented | Explicitly selected facts can be ingested. Integration docs state ordinary turns are not automatically copied/embedded (`sync_turn` no-op); no automatic extractor is claimed. |
| Provenance and isolation | Implemented but unverified for live profile isolation | Source references and profile-derived namespace; read-only source lookup. A-to-B-to-A live test not run. |
| Subagent read-only memory | Implemented in the current working tree but unverified | Modified, uncommitted changes in `agent/agent_init.py`, `agent/memory_manager.py`, `tools/delegate_tool.py`; new subagent tests exist. Not present in pinned baseline by construction. |
| Prime-inspired context formation | Partially implemented / naming resemblance only | ContextBuilder is deterministic value-per-estimated-token selection with bounded context; no evidence of a Prime algorithm. |
| Prime-inspired learning | Not implemented as an active learning loop | `prime_learning.py` stores/proposes/validates artifacts, but no active runtime caller was found. No learning comparison. Team B AVO code was not modified. |
| Existing performance scripts and logs | Measurement scripts implemented; existing run logs not found in benchmark-local scope | `memd/scripts/measure.py`, storage/context benchmark scripts; not a whole-system A/B harness. Tests were not run. Benchmark-local search found no session/usage logs before this task. |

### Earlier planned scenario execution status (historical)

| Scenario/workload | Status |
|---|---|
| A: short conversation | Not run; no supported isolated Python agent runtime |
| B: long conversation | Not run; no isolated authenticated profile |
| C: multi-session recall | Not run; memory seeding and provider execution unavailable |
| D: 1,000 / 10,000 memory recall | Agent comparison not run; component pilot covered 100 memd records |
| E: delegated memory task | Not run; requires live agent and process-tree/token accounting |
| F: constrained context budget | Not run; requires equivalent live profiles and provider tokens |
| Long-running multi-session workload | Not run |
| Learning-system comparison | Not run; Team A active learning loop not implemented |

### Live warm-ups (unmatched; excluded from the A/B results)

| System | Provider / model | Calls | Input tokens | Output tokens | Total tokens | Correct | Memory source verified |
|---|---|---:|---:|---:|---:|---|---|
| Original Hermes (earlier, unmatched warm-up) | `openai-codex` / `gpt-6-luna` | 1 | 17,288 uncached; cache unavailable | 12 | 17,300 | Yes | Yes; native prompt loaded 100 entries |
| Harmes + memd (B-only verification) | `openai-codex` / `gpt-6-luna` | 2 | 17,986 uncached + 17,280 cached | 55 | 35,321 | Yes | Yes; `pilot-exact` retrieved and selected |

Both calls are warm-ups only and excluded from `summary.csv` comparisons. They were run at different times and are not matched repetitions. B has a verified 100-record isolated database and a successful live retrieval and answer. The earlier B failure was superseded by this separate successful run; its answer cause remains unknown. No measured repetitions ran.

### Comparison table

| Metric | Original Hermes | Harmes + memd | Change | Interpretation |
|---|---:|---:|---:|---|
| Idle RAM | See measured section above | See measured section above | See measured section above | Two live pairs; process-tree sampler |
| Peak RAM | See measured section above | See measured section above | See measured section above | Two live pairs; process-tree sampler |
| Input and total tokens | See measured section above | See measured section above | See measured section above | Provider receipts, two live pairs |
| Task completion time | See measured section above | See measured section above | See measured section above | Two live pairs |
| Retrieval latency | Not applicable to native A path | See measured section above | Not comparable | B measured separately at 100/1,000/10,000 core records |
| Answer accuracy | See measured section above | See measured section above | See measured section above | A 1/2; B 2/2 |
| Storage size | Native A / memd B differ | See raw scaling receipts | Not comparable | Architecture-specific stores |

## C. Detailed performance analysis

| Scenario | Dataset | Agents | Metric | Original A mean | Modified B mean | Absolute change | Change % | Savings % |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |

The measured section above is the current source for RAM, token, and task-time results. The standalone component pilot and daemon scaling rows remain component measurements, not complete agent A/B comparisons. Subagent concurrency, multi-session behavior, long-running growth, and learning remain unmeasured.

### Standalone memd component pilot (not an A/B result)

| Measurement | Observed |
|---|---:|
| memd daemon idle working set | 128.97 MiB |
| memd daemon sampled peak working set | 134.03 MiB |
| 100-record ingestion total | 1871.824 ms |
| per-record ingestion median | 10.500 ms |
| one retrieval request | 19.857 ms |
| database footprint | 1.64 MiB |
| one-query hit@5 | True |
| provider calls / model tokens | 0 / N/A |

The hit@5 value is one query's expected-record hit, not a Recall@5 estimate or answer correctness. Working-set values include only the memd daemon. The raw event file preserves per-record ingestion latencies.

## D. Visualizations

The eight SVG files in `charts/` are generated from raw measurements. Empty charts explicitly say “No measured data”; component-only rows are not presented as A/B comparisons.

## E. Earlier bottleneck note (superseded)

The two-pair analysis and token-free scaling evidence above supersede this earlier no-measurement note. The older standalone component pilot remains explicitly B-only.

## F. Earlier conclusion (superseded by measured conclusions above)

Use the current measured conclusions above. Historical values below describe earlier one-off B-only work and are not part of the current A/B sample.

## G. Historical blockers and reproducibility notes

- The prior upstream warm-up is unmatched and excluded from any future A/B measured repetition. This verification run invoked B only.
- The B run created a unique isolated synthetic profile, verified 100 database records before the run, retrieved the expected record, and used the profile-derived main and `:user` namespaces. No existing profile or real memory database was used.
- The prior wrong answer's cause remains undetermined because its sanitized receipt did not retain the answer. The new worker retains only the correctness boolean and safe metadata.
- WMI access was denied, and the supplied baseline directory is outside the writable workspace. Git metadata was read with a per-command safe-directory option; no global Git setting was changed.
- New isolated benchmark homes were provisioned under `%LOCALAPPDATA%\hermes\profiles`; no existing profile or production memory database was modified. No upstream process ran in this task, and the pinned upstream source was not modified.
- These blocker statements predate the two complete measured pairs and are retained as history only. See the measured section and current limitations above for the completed run counts and remaining blockers.
