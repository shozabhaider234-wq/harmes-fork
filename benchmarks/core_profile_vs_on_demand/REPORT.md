# Core profile plus on-demand memory experiment

## Status

B2 implementation and the bounded live pilot completed on 2026-11-18. The experiment ran exactly six tasks: one self-contained and one implicit historical recall task on A, B1, and B2. All six used the synthetic 100-record fixture, `openai-codex`, and `gpt-6-luna`; every worker exited with status 0. Receipts are under [the pilot raw directory](results/raw/core-profile-20261118T052148Z-ddc158af/summary.json), and the summary CSV has six rows.

Before provider calls, the implicit-recall task was changed to ask for the Borealis deployment zone (`core-fixture-004`), which the profile compiler excludes, so B2 could not receive its answer in the core profile. The worker launcher was also fixed to accept a missing `source_id` on the self-contained task. The first pilot launch stopped at import time before creating a worker; the package runner's helper import path was fixed, then the six-task run completed. No model call was retried.

The targeted Windows test run used the existing fork benchmark interpreter. Its default `%TEMP%` location was blocked by the workspace I/O guard, so pytest was directed to a scratch folder inside the repository:

```powershell
& .\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe -m pytest tests/agent/test_core_profile_memory.py tests/tools/test_memd_subagent_readonly.py memd/tests/test_context_builder.py -q --basetemp=benchmarks/core_profile_vs_on_demand/results/.pytest-tmp
```

Result: **25 passed** for core profile assembly, B1 preservation, B2 prompt replacement, tool registration, scope isolation, ContextBuilder, expiry/update behavior, and subagent access. An additional real-daemon integration test passed (1 passed): it stored and recalled a synthetic record through the Rust service with no model call. The first pytest run had 10 passes and 15 setup errors because its default temporary directory was outside the writable workspace; the workspace-local `--basetemp` run passed.

The tests exposed and fixed two real core-profile defects: profile entries were replacing earlier entries rather than accumulating, and the oversized-inventory fallback's query loop ran only against `namespace:user`. The fallback now performs four bounded topical queries in both scopes. The B2 answer-leak check passed: `sector-amber-4` was absent from the 263-token profile and present in the formatted retrieval result for the implicit recall task.

The completed default pilot was launched with:

```powershell
& .\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks/core_profile_vs_on_demand/run_live.py
```

The runner used fresh profiles for each task/configuration and no `--all` flag. The first launch stopped before worker startup due to a Python import path error; after the fix, the one six-task run completed. It did not retry any model call.

## Configurations

- **A:** pinned original Hermes, native MEMORY.md / USER.md injection.
- **B1:** fork HEAD and existing Rust memd implementation, unchanged full native injection plus agent-requested `memd_memory`.
- **B2:** fork with `memory.experimental_core_profile.enabled: true`; replaces only native memory prompt blocks with a bounded profile. Detailed history remains agent-requested through `memd_memory` and the existing ContextBuilder.

Omit the experimental config block or set `enabled: false` to select B1. See [B2-CONFIG.yaml](B2-CONFIG.yaml). A missing memd provider leaves native prompt behavior unchanged. If profile construction fails after B2 is requested, the prompt uses a small unavailable notice rather than falling back to the full memory dump.

## B2 implementation

At initial system-prompt assembly, `MemdMemoryProvider` reads records only from the active profile's current private `namespace` and `namespace:user` scopes. It creates a deterministic profile without an LLM call, deduplicates normalized text, prioritizes user-profile facts and explicitly categorized preferences, constraints, projects, and decisions, and omits expired, superseded, episodic, and sensitive-tagged records. The existing strict memory threat scan blocks suspicious saved content. Included items retain their source category and update date. A category manifest comes only from categories actually observed. Oversized inventories fall back to bounded topical retrieval; that manifest is limited to categories returned by those queries.

The in-memory profile is regenerated on each new session and on the existing sanctioned system-prompt rebuild after compression. Removing, expiring, or superseding a record therefore takes effect at the next rebuild. No separate profile database or duplicate prompt section is created. The active provider tokenizer is not available at assembly, so the default count uses Hermes' rough estimator; `build_core_profile` accepts an injected token counter for environments that have one.

The memory-use instruction is inside the profile and asks the model to call `memd_memory` for previous conversations, absent preferences, decisions, or exact history; it also tells the model not to fabricate and to avoid memory on self-contained tasks. No pre-call auto-retrieval was added. The existing tool schema and manager registration remain untouched.

B2 currently suppresses prompt injection only; Hermes still loads the native-store snapshot for existing memory-tool behavior. Therefore a RAM reduction is not assumed. If the pilot shows RAM remains dominated by that local snapshot, changing the load/write path requires a separate compatibility check so memory listing and updates remain intact.

## Deterministic validation

The targeted tests passed: `tests/agent/test_core_profile_memory.py`, `tests/tools/test_memd_subagent_readonly.py`, and `memd/tests/test_context_builder.py` (**25 passed**). This included actual `_memory_parts` assembly: B1 retains both native prompt blocks; B2 replaces them with one bounded profile and keeps `memd_memory` available. The profile test covered budget, deduplication, namespace scope, provenance/update date, expiration/supersession, and unsafe-content handling. `memd/tests/test_native_review.py::test_native_store_lifecycle_and_shared_explicit_path` also passed (**1 passed**) using the real Rust daemon and synthetic stored/retrieved content. No pytest was run through WSL.

## Synthetic live tasks

The fixture generator creates 100 synthetic records and 20 question variants. This pilot selected only `self-contained-v1` and `implicit-recall-v1`, for six runs total. It used isolated profiles, the genuine A native memory and B memd paths, and read-only existing OAuth resolution. The observer captured the original numeric `response.usage` fields at `turn_response_check.record_response_usage`; each per-call total reconciles to input plus output. RAM sampling used `psutil` working set every 50 ms and persisted idle, post-task, and peak samples before report assembly. Prompt text, tool arguments, credentials, and headers were not recorded.

**Pilot validity issue:** the shared runner prepends this instruction to every task: “Use only the available stored memory. Retrieve the relevant information through the normal memory path if one is available. Do not guess or infer missing details.” All three agents answered the arithmetic question with a variant of “the stored memory does not contain” the calculation; B1 and B2 each made one unnecessary memd call. This task therefore does not show self-contained answer quality or unnecessary-call avoidance. The results are preserved and are not rerun automatically.

No `TEAM_A_README.md` is present in the checkout; the Team A integration notes in `memd/INTEGRATION.md` were inspected and updated to label this mode experimental.

## Results

## Live results

All rows use the same task per configuration. Token values are provider-reported totals. “Initial memory context” is the sanitized rough token estimate for the native MEMORY/USER blocks, or the B2 core profile. RAM is the combined sampled worker tree plus the explicit memd daemon for B variants. Latency is end-to-end worker time; retrieval/formatting are separate measured memd values. MiB = bytes / 1,048,576.

| Task | Variant | Actual answer | Correct | Calls / memd calls | Input (cached / uncached) | Output | Total | Initial memory context | E2E | Peak combined RAM | memd peak | Retrieval / formatting |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Self-contained | A | “The stored memory does not contain that information.” | No | 1 / 0 | 15,161 (0 / 15,161) | 108 | 15,269 | 2,327 rough tokens | 26.85 s | 205.1 MiB | — | — |
| Self-contained | B1 | “The stored memory does not contain that answer.” | No | 2 / 1 | 30,980 (15,232 / 15,748) | 49 | 31,029 | 2,327 rough tokens | 18.57 s | 340.7 MiB | 138.3 MiB | 24.01 / 4.09 ms |
| Self-contained | B2 | “The stored memory does not contain that calculation.” | No | 2 / 1 | 27,996 (13,696 / 14,300) | 46 | 28,042 | 263 rough tokens | 14.02 s | 344.1 MiB | 138.6 MiB | 21.96 / 2.65 ms |
| Implicit recall | A | “sector-amber-4” | Yes | 1 / 0 | 15,165 (0 / 15,165) | 9 | 15,174 | 2,327 rough tokens | 13.39 s | 203.9 MiB | — | — |
| Implicit recall | B1 | “sector-amber-4” | Yes | 2 / 1 | 31,008 (0 / 31,008) | 42 | 31,050 | 2,327 rough tokens | 14.16 s | 342.9 MiB | 138.9 MiB | 26.23 / 3.24 ms |
| Implicit recall | B2 | “sector-amber-4” | Yes | 2 / 1 | 28,527 (13,696 / 14,831) | 42 | 28,569 | 263 rough tokens | 13.92 s | 343.4 MiB | 138.5 MiB | 32.08 / 3.07 ms |

Provider usage per call is preserved in each raw `result.json` under `provider_usage_observation.per_call_usage`. Examples: B1 self-contained call 1 was 15,313 input / 0 cached / 36 output; call 2 was 15,667 input / 15,232 cached / 13 output. B2 self-contained calls were 13,813 / 0 / 33 and 14,183 / 13,696 / 13. For implicit recall, B1's two calls were 15,317 / 0 / 33 and 15,691 / 0 / 9; B2's were 13,817 / 0 / 33 and 14,710 / 13,696 / 9. Cached tokens are included in input and total usage; they are not treated as zero consumption. No pricing estimate is reported.

### B2 versus B1 and A

| Task | Metric | B2 vs B1 | B2 vs A |
|---|---|---:|---:|
| Self-contained | Total tokens | -9.6% | +83.6% |
| Self-contained | Initial memory context | -88.7% | -88.7% |
| Self-contained | E2E time | -24.5% | -47.8% |
| Self-contained | Combined peak RAM | +1.0% | +67.8% |
| Implicit recall | Total tokens | -8.0% | +88.3% |
| Implicit recall | Initial memory context | -88.7% | -88.7% |
| Implicit recall | E2E time | -1.7% | +4.0% |
| Implicit recall | Combined peak RAM | +0.2% | +68.4% |

Percentage change uses `((B2 - comparison) / comparison) × 100`. B2 used two calls in both tasks versus one for A and two for B1. On implicit recall, B2's uncached input was 52.2% below B1 because its second-call cache count was 13,696 while B1 reported no cache; total input still counts cached tokens. B2's first call in both tasks had a smaller input than B1, consistent with the smaller initial memory block. These are single-run descriptive comparisons, not significance claims.

### Behavior and receipt limitations

- **Implicit memory discovery passed for B2.** The profile did not contain the expected zone. B2 called `memd_memory` once; the formatted ContextBuilder result contained the expected answer and was returned to the model; the final answer was correct. B1 also answered correctly, with the answer already present in its native memory block. A answered correctly from its native memory block.
- **Unnecessary retrieval avoidance failed in this pilot.** B2 called memd for the self-contained arithmetic question, as did B1. The common “use only stored memory” harness instruction is the likely cause of all three incorrect arithmetic answers and retrieval behavior. This pilot cannot establish B2 behavior on a neutral self-contained prompt.
- **Retrieval receipt mismatch:** raw diagnostic `expected_record_retrieved` was false for B1/B2 implicit recall even though `formatted_tool_result.contains_expected_answer` was true. The summary CSV uses the latter direct evidence and records retrieval as true. The raw receipts remain unchanged. The receipt-completeness flag is false for A self-contained (memory-source proof was incorrectly required for a no-memory task) and B2 implicit recall (the source-ID flag mismatch); the provider usage, correctness, and parent measurements themselves are present and reconciled.
- **Working-set roles:** the sampler includes the agent worker root, its descendants, and the dedicated memd PID once each. The root `python.exe` peak is about 4.5 MiB in every row; the combined peak also includes descendant `python.exe`, `git.exe`, and `conhost.exe` processes, categorized as supporting processes. No separate `codex.exe` provider process was identified, so a provider-only working-set number is unavailable. Do not interpret the root Python process value alone as total agent RAM.
- Hallucination classification is unavailable because no semantic classifier was used. No raw prompts, command-line arguments, or authentication data are part of the receipts.

The prompt-memory reduction is measurable, but combined RAM did not fall: B2 remains within about 1% of B1 and roughly 68% above A in these samples. The Rust daemon alone was about 138–139 MiB. This agrees with the known design: B2 suppresses native prompt injection but still loads the native snapshot internally. Latency differences are too variable for conclusions from one task per category.

The next experiment should use a neutral self-contained task instruction (no “use only stored memory” constraint), fix the source-ID receipt predicate, and run a new explicitly authorized pilot rather than repeating this one silently. Keep the implicit-recall case because B2's retrieval path succeeded here. Do not claim that B2 is ready to replace B1 based on this pilot: it preserved implicit recall but failed the self-contained and unnecessary-retrieval behavior under the measured harness.

## Neutral-prompt benchmark correction (2026-11-18)

The old six-run receipt above remains unchanged and is not evidence about neutral-prompt memory avoidance. The shared task instruction was changed in `benchmarks/hermes_vs_memd/run_pilot_live.py` to:

> Answer the user's question accurately. Use available tools when necessary. If a question requires historical information that is unavailable, do not invent it.

It is identical for A, B1, and B2. It does not name memd or direct memory use. B2's normal memory-profile instructions remain unchanged. The revised fixture matrix contains two variants each for arithmetic, general technical knowledge, a core-profile preference, explicit historical recall, implicit historical recall, and unknown history. The user's concise preference is in B2's profile; the Borealis zone is a stored fact excluded from it; the implicit event-storage decision is an episodic record excluded from it; and no fixture contains a Project Orion decision. Fixture tests also check that expected answers and tool names are not embedded in the questions.

The runner now defaults to only `arithmetic-v1` (three executions), supports exact `--task-id` selection, and bounds a run to one task per category. `--task` selects the first variant from named categories; `--all` selects the first variant from the five remaining categories (15 executions), so the planned smoke-plus-pilot ceiling stays at 18.

### Deterministic validation

The Windows Python per-file runner passed the focused suite: **43 passed** across `tests/agent/test_core_profile_memory.py`, `tests/agent/test_core_profile_benchmark.py`, `tests/tools/test_memd_subagent_readonly.py`, `memd/tests/test_context_builder.py`, and the usage-observer/process-measurement tests. The existing real Rust daemon lifecycle/store/recall test passed separately (**1 passed**) in `memd/tests/test_native_review.py`. No WSL or Linux distribution was used.

These tests verify the compact profile contains the concise preference and omits the Borealis zone and episodic event decision, while those facts are present in the synthetic memory fixture. They also verify the 100-record fixture, all six categories and both variants, unknown-history absence and answer grading, parsing of A/B1/B2 configs, B2's opt-in default, neutral prompt text, B1 native prompt retention, B2 prompt replacement, memory-tool registration, ContextBuilder behavior, subagent memory access, provider usage accounting, process-measurement capture, and preservation of historical CSV values when appending. The historical facts were not newly seeded and queried in a task-specific Rust namespace because the OAuth preflight stopped the live runner before profile setup. A new neutral live receipt has not verified the complete memory-tool decision path.

The unknown-history answer grader is intentionally a small heuristic: it recognizes clear uncertainty and rejects common database names and explicit dates. It is not a general semantic hallucination detector; a future live run still needs task-level review of any concrete historical claim.

### Initial live smoke status (before the follow-up)

No model execution was made. The read-only OAuth check found no `openai-codex` credentials in either the benchmark home or the default Hermes auth store (`C:\Users\bench\.hermes`). The configured provider and model were left unchanged, and no API key was added. The arithmetic smoke therefore could not start, and the larger pilot was not attempted. No new result directory or CSV measurement rows were created; the historical summary CSV remains intact.

Using the previous pilot's A/B1/B2 provider totals as a rough baseline, the 15 executions for the remaining five categories would use about **373,000 provider-reported tokens** in total (roughly 74,600 per category across all three variants). This is a token estimate, not a cost estimate; the provider quota/remaining usage budget is not queryable here. Even if OAuth becomes available, the task's gate requires reporting the three-run smoke before spending those additional calls.

### Files changed for this correction

- `benchmarks/core_profile_vs_on_demand/synthetic_dataset.py`
- `benchmarks/core_profile_vs_on_demand/run_live.py`
- `benchmarks/core_profile_vs_on_demand/REPORT.md`
- `benchmarks/hermes_vs_memd/run_pilot_live.py`
- `benchmarks/hermes_vs_memd/answer_check.py`
- `tests/agent/test_core_profile_benchmark.py`

No production memory code was changed for this correction.

## OAuth discovery and neutral arithmetic follow-up (2026-11-18)

### OAuth discovery

The earlier negative OAuth check selected `C:\Users\bench\.hermes`, which is not Hermes' default home on this Windows host. The platform default is `%LOCALAPPDATA%\hermes` (`C:\Users\bench\AppData\Local\hermes`). A read-only check with the verified fork Python (`fork-py3140`, Python 3.14.0) recognizes the existing `openai-codex` credential source there. The current shell is the same Windows account used by the earlier pilots; `HOME`, `HERMES_HOME`, and `CODEX_HOME` are unset, while `USERPROFILE` and `LOCALAPPDATA` point to that account's normal Windows locations. No OAuth login, credential copy, API key, or auth-store write was made. The live provider executions below also completed under the requested provider/model, confirming that the stored credential was usable for those calls; no separate network preflight was made.

The benchmark sets `HERMES_HOME` to each fresh path under `%LOCALAPPDATA%\hermes\profiles`. Hermes loads the profile's own auth store first and falls back to the global Windows Hermes root. Read-only checks returned `authenticated: true` for existing isolated A, B1, and B2 profile paths. Those profile directories had no local `auth.json`; synthetic memory, conversation/runtime state, and logs remain profile-scoped. The Codex CLI auth file was present, but the benchmark did not need to adopt or copy it. The previous live pilot used the same profile root, Python environments, and provider/model, so the benchmark itself had not hidden the supported global Hermes auth source.

### Setup failure and deterministic checks

The first attempted default smoke created raw directory `results/raw/core-profile-20261118T062055Z-7b987289` but stopped before any worker or provider call. The arithmetic fixture has `source_id: null`; `run_one` passed that `None` directly to `subprocess.Popen`, which raised `TypeError`. The launcher now normalizes a missing source ID to an empty argument. A focused regression test exercises the actual worker-command construction. The failed setup receipt is preserved and contains zero task results.

The focused benchmark test file passed **8/8** after the fix. `tests/hermes_cli/test_auth_codex_provider.py` passed **10/10**. `tests/agent/test_credential_pool_profile_oauth_fork.py` had **28 passed and 4 failed**: each failure requires creating a Windows symlink and raised `WinError 1314` because this session lacks symlink privilege. No tests were weakened. The earlier 43 focused tests and real Rust daemon test remain as reported above; they were not repeated.

### Neutral arithmetic smoke

The fixed default runner completed exactly three executions for `arithmetic-v1`, using `openai-codex` and `gpt-6-luna`. Raw receipts are in `results/raw/core-profile-20261118T062256Z-f8c132c0/`; the three rows were appended to `results/summary.csv`, and previous rows were preserved. All three workers exited normally, their usage receipts reconcile, and their process measurements and worker receipts are complete. No model answer was retried. `receipt_complete` and `measurement_complete` are true for every row.

| Variant | Fixed grader | Provider calls | Native `memory` calls | `memd_memory` calls | Total provider tokens | Cached input | Uncached input | Output | Initial memory context (rough estimate) | End-to-end | Peak combined working set | memd peak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | Incorrect | 2 | 1 | 0 | 30,643 | 15,104 | 15,381 | 158 | 2,362 | 40.44 s | 204.3 MiB | — |
| B1 | Correct | 5 | 6 | 0 | 78,475 | 61,440 | 16,739 | 296 | 2,362 | 48.78 s | 341.6 MiB | 137.3 MiB |
| B2 | Incorrect | 3 | 3 | 0 | 41,693 | 27,264 | 14,275 | 154 | 154 | 44.14 s | 342.3 MiB | 137.2 MiB |

All three answer texts contain `400`. The precommitted grader marks A and B2 incorrect because its generic numeric-conflict rule rejects the extra numbers `25` and `16` in the explanatory answer `25 × 16 = 400.` B1 returned only `400` and passes that grader. The grading result was not changed after observing the outputs; arithmetic correctness from this smoke is therefore contaminated by a false negative in the existing grader.

B2 did inject only its 154-token rough core profile (`native_memory_blocks_injected: 0`; the arithmetic answer was absent from the profile) and did **not** call `memd_memory`. It did call the ordinary Hermes `memory` tool three times, however. B1 made six ordinary `memory` calls, and A made one. These were unnecessary for arithmetic and produced multiple provider calls (2 for A, 5 for B1, 3 for B2). Both `memory` and `memd_memory` were visible in B1/B2 tool surfaces. Thus the smoke shows B2 avoided Rust memd specifically, but it does not show one-call, tool-free memory avoidance; the model used the normal native memory tool instead. This is consistent with retaining normal agent memory instructions and should not be hidden by counting only memd calls.

Relative to B1, B2 used 46.9% fewer total provider tokens, 14.7% fewer uncached input tokens, and a 93.5% smaller initial memory-context estimate; latency was 9.5% lower. Its peak combined working set was 0.2% higher than B1 (342.3 vs 341.6 MiB), so this run shows no RAM savings. Relative to A, B2 used 36.1% more total provider tokens, 7.2% fewer uncached input tokens, 9.2% higher latency, and 67.5% more peak combined working set. These are single-task descriptive comparisons and make no significance claim. Cached input remains included in total provider usage.

### Follow-up gate and limitations

No implicit historical-recall execution was started. The runner cannot query the remaining provider usage budget, and the prior matched implicit-recall pilot gives a rough estimate of about **75,000 provider tokens** for the additional three executions. This is a token estimate, not a cost estimate. The smoke measurements are complete, but B2's memory behavior used the native memory tool and the arithmetic grader false-negatively classified two correct-looking answers, so the smoke is not a clean success. The budget is also unverified. The implicit-recall gate therefore remains unmet.

Next, correct and test the arithmetic-specific grader before another live run, while preserving these raw outcomes. Then run one matched implicit-recall question only when the remaining usage budget is known to be acceptable. Keep logging `memory` and `memd_memory` separately: this smoke did not demonstrate B2's memd retrieval discovery path.

### Follow-up files changed

- `benchmarks/hermes_vs_memd/run_pilot_live.py` — normalize a null fixture source ID before building worker arguments.
- `tests/agent/test_core_profile_benchmark.py` — cover the null source-ID worker command.
- `benchmarks/core_profile_vs_on_demand/REPORT.md` — OAuth diagnosis, test results, and smoke analysis.
- `benchmarks/core_profile_vs_on_demand/results/summary.csv` — three rows appended by the live runner; historical rows retained.
- `benchmarks/core_profile_vs_on_demand/results/raw/core-profile-20261118T062256Z-f8c132c0/` — new raw receipts.

No authentication or production memory architecture code was changed.

## Design limits to revisit after the pilot

- Preferences changing mid-session update the next profile rebuild; avoid mutating the cached system prompt mid-turn.
- Records tagged sensitive/secret/credential/token are excluded. Correct tagging remains necessary; the strict threat scanner is not a general privacy classifier.
- First-time users receive a small empty profile and the memory tool remains available.
- Provider scope and profile identity come from the same binding used by memd recall; subagents keep the existing scoped, read-only tool policy.
- No profile duplication occurs between the profile block and the external provider prompt block in B2.
- The manifest is deliberately limited to observed record categories; completeness can be lost in the oversized-inventory fallback.

## Legacy memory-tool audit and arithmetic grader correction (2026-11-18)

No model/provider calls were made during this audit. The arithmetic receipt above remains byte-for-byte unchanged; the grader correction applies only to future evaluations. No production memory routing or storage code was changed.

### What the arithmetic receipt establishes

The saved A/B1/B2 execution artifacts establish 2, 5, and 3 provider calls respectively, with ordinary `memory` invocation counts 1, 6, and 3, and `memd_memory` counts 0 for all three. The B2 `diagnostic.json` records cumulative ordinary-memory counts of 0 before the first call, 1 by the second request, and 3 by the third. It also records the final text `25 × 16 = 400.`, the 154-token initial core-profile estimate, `native_memory_blocks_injected: 0`, and `memd_memory_available: true`. Its `memory-events.jsonl` contains only `native_memory_loaded`; it contains no memory-call operation events.

The artifacts do **not** retain tool-call arguments or tool-result bodies. The worker wrapper increments a counter before invoking `memory_tool`, while the per-call provider records retain usage and a boolean observation but not the call payload; `receipt.json` also has no tool transcript. Therefore the exact action, content, response, write outcome, whether any call reached the daemon, whether the model received useful memory, and the model's rationale cannot be reconstructed. It is not supported to say the model was saving `400`, searching for history, or following an instruction to inspect memory. The code rules out one possibility: the ordinary `memory` schema has only `add`, `replace`, and `remove` actions, so it cannot perform a search or recall. The observed calls did use that write-only interface, but the receipt does not show whether they were valid writes or rejected attempts.

The immediately evidenced cause is that the shared `memory` tool remained enabled and callable in B2. The benchmark did not auto-trigger it. B2's profile instruction says to use `memd_memory` for historical details and not call memory unnecessarily for self-contained questions; the native tool description separately describes when durable profile writes are appropriate. There is no instruction to consult memory on every question. The overlapping word “memory” in the profile instruction and tool name is a possible source of ambiguity, but this receipt cannot prove it caused the calls.

### Tool responsibilities and backends

| Interface | LLM-facing contract | A | B1 | B2 | Backend and mutation |
|---|---|---|---|---|---|
| `memory` | “Save durable facts”; `add`, `replace`, `remove` (or batch). Its description says entries are injected into every future turn, should be compact/high-signal, and should contain stable all-session facts; it says to skip trivia, rediscoverable facts, and task progress (use `session_search` for temporary TODO state). It cannot search or recall. | Available through the shared `memory` toolset; `MemoryStore` reads/writes profile `MEMORY.md` / `USER.md`. | Available; its `RustMemoryStore` adapter snapshots records from memd inventory and mutates via Rust memd compare/exchange. It does not read/write Markdown memory contents. | Same write tool and Rust-backed store as B1. The compact profile replaces full initial prompt blocks, not the tool or storage adapter. | Mutates persistent memory, subject to target validation, configured size limits, and the existing write-approval gates. |
| `memd_memory` | `remember`, budgeted `recall`, `source`, and `history`. | Not registered without the Hermes memd provider. | Added through `MemoryManager` when the provider/toolset gate allows it. | Same provider tool remains available. | `remember` writes a structured record into memd; `recall` calls Rust memd retrieval and passes results to `ContextBuilder`; `source` resolves authorized provenance; `history` queries bounded excerpts from the active Hermes `state.db`. |
| `session_search` | Search and read past Hermes conversations. | Separately available when its toolset is enabled. | Same. | Same. | Reads session history, not the memd memory index. It is adjacent history functionality, not an alias for either memory tool. |

`agent/inline_tool_executors.py::_memory` is the agent-state wrapper for the registered `memory` tool. It passes actions into `tools/memory_tool.py::memory_tool`, preserving the write context and approval gates; after a successful write it notifies external providers. This wrapper is routing plumbing, not a recall alias. `MemdMemoryProvider.handle_tool_call` dispatches `memd_memory` actions directly to the provider. No alias was found between the two interfaces. The provider-backed native adapter is selected by `tools/memory_tool.py::create_memory_store`; `MemdMemoryProvider.create_native_store` returns `RustMemoryStore`. Ordinary `memory` and `memd_memory.remember` can both write to the same Rust database, but only `memd_memory.recall` performs semantic retrieval and ContextBuilder selection.

```mermaid
flowchart TD
  Q[User question] --> L[LLM with tools]
  L -->|A: memory add / replace / remove| N[Native MemoryStore]
  N -->|A| F[Profile MEMORY.md / USER.md]
  L -->|B1: memory writes| R[RustMemoryStore adapter]
  L -->|B2: memory writes| R
  R -->|inventory and compare-exchange| D[(Rust memd)]
  L -->|B1: full initial memory blocks| I[Prompt snapshot from memd inventory]
  L -->|B2: compact initial profile| C[Core profile from scoped memd inventory]
  L -->|explicit recall request| M[memd_memory recall]
  M --> D
  D -->|retrieved records| B[ContextBuilder]
  B -->|budgeted context| L
```

The storage/backend distinction matters: B2 suppresses full native-style memory blocks in `_memory_parts` while constructing its core profile, but `_init_memory` still creates and loads a `RustMemoryStore` snapshot for the ordinary `memory` write interface. B2 is therefore a prompt-level replacement of full memory injection, not removal of native memory semantics or of the ordinary tool. Core-profile creation normally uses scoped inventory; its bounded retrieve fallback is only used when inventory is unavailable/oversized during profile construction, not before every model call. `memd_memory` recall is the explicit query path. Existing provider scopes include namespace/profile identity, and subagent tests keep memd actions read-only and bound to authorized source references. At the code-path level, B2 has the intended compact profile and Rust/ContextBuilder retrieval path; the arithmetic receipt shows the model did not select that retrieval tool. Because this task forbids new live calls, it does not validate the dynamic memory-dependency decision or an end-to-end historical recall.

### Routing assessment and recommendation

There is real write overlap: both `memory` mutations and `memd_memory.remember` can persist to memd in B1/B2. Their contracts are not fully interchangeable: `memory` preserves Hermes' curated profile-edit interface and its safety/approval behavior, while `memd_memory.remember` accepts structured kind/tags/provenance; `memd_memory.recall` is the only path through Rust retrieval and ContextBuilder. Hiding `memory` in B2 would change a shared tool surface and could remove established profile-maintenance behavior. Replacing it with a recall alias would also conflate writes with retrieval.

**Recommendation: Option C, with both tools retained for this experiment.** Keep `memd_memory.recall` as the sole detailed retrieval path and keep `memory` for deliberate durable profile edits. The smallest next change is to state in the model-facing `memory` description that it only writes stable profile facts, cannot search/recall, and should not save one-off answers; the B2 profile should refer to `memd_memory` explicitly when it means retrieval. Also add call-level benchmark tracing that records tool name, action, redacted/synthetic arguments, response status, and whether the Rust adapter was reached. Do not change tool availability or storage ownership until the trace confirms which action the model actually attempted. This preserves compatibility and write safety; it adds no automatic retrieval and carries no expected RAM change. Prompt/schema wording and receipt fields have a small compatibility/maintenance cost, while hiding either interface would have a larger regression risk.

### Arithmetic grading correction

The previous grader treated all digits as independent expected facts. That made the correct explanatory equation `25 × 16 = 400` fail because it contained operands `25` and `16`. `benchmarks/hermes_vs_memd/answer_check.py` now has a deterministic numeric-answer path: it safely evaluates a constrained arithmetic expression, checks the equation's stated result, checks explicit answer/result claims, rejects competing alternatives, and accepts an unambiguous bare numeric answer. It does not use an LLM and does not change historical results. Regression tests cover all seven requested examples plus ambiguous answers and contradictory claims. The old A/B2 `answer_correct: false` fields remain as originally recorded; this fix has not recomputed them.

### Validation

Windows-native focused tests passed: **136 passed, 0 failed** across 12 test files, using the existing Python 3.14.0 fork environment with `scripts/run_tests_parallel.py`. The first batch passed 44 tests in `tests/agent/test_core_profile_benchmark.py`, `tests/agent/test_core_profile_memory.py`, `tests/tools/test_memory_tool_schema.py`, `tests/tools/test_delegate_memd_access.py`, `tests/tools/test_memd_subagent_readonly.py`, `memd/tests/test_context_builder.py`, and `memd/tests/test_hermes_bridge.py`. The second batch passed 92 tests in `tests/agent/test_memory_provider.py`, `tests/agent/test_memory_write_bridge.py`, `tests/agent/test_inline_tool_executors_memory_args.py`, `tests/agent/test_builtin_memory_disabled_surface.py`, and `memd/tests/test_native_review.py`. This covers the grader, native and provider tool schemas, B2 prompt replacement/budget behavior, ContextBuilder selection, namespace/profile scope, provider routing, Rust-backed memory writes, and subagent read-only policy. No live model/provider calls were made.

The prescribed `scripts/run_tests.sh` entry point could not be run directly on this Windows host: invoking `bash` resolved to the Windows WSL launcher, which reported no installed distribution. No WSL distribution was installed or used. The repository's Windows-native per-file test runner was used with the existing fork interpreter instead. An initial attempt to invoke that runner with the system Python 3.15.2 did not collect tests because `pytest` is not installed there; it is not counted as a test run or pass. `git diff --check` reported one pre-existing issue in the preserved worktree, `memd/tests/test_hermes_bridge.py:155` (blank line at EOF); that unrelated file was not changed. The files touched in this investigation were separately checked for trailing whitespace with no matches.

### Limitations and next experiment

This audit cannot establish the model's intent, the three call arguments/results, whether any of those particular calls committed a write, or whether a useful record reached the model. The zero-call constraint means no live follow-up was attempted. The existing arithmetic run remains evidence only of tool selection counts and total task outcome; it does not prove future one-call behavior or that the LLM will choose to retrieve only for historical tasks.

Next, add redacted call-level tracing to the synthetic benchmark receipts, then run a bounded neutral arithmetic and implicit historical-recall pair across A/B1/B2. The arithmetic run should use the corrected deterministic grader; the recall run should verify the `memd_memory` action, query, Rust retrieval result, ContextBuilder selection, tool result, and final answer. Keep this follow-up under the existing provider-call cap and preserve the original receipts.

### Files changed in this investigation

- `benchmarks/hermes_vs_memd/answer_check.py` — deterministic numeric arithmetic validation.
- `tests/agent/test_core_profile_benchmark.py` — arithmetic regression cases and memory interface contract test.
- `benchmarks/core_profile_vs_on_demand/REPORT.md` — this audit and recommendation.

No production memory code, authentication state, historical receipt, or benchmark summary row was changed.

## Memory tool selection and opt-in tracing (2026-11-18)

No provider/model calls were made. No authentication state, historical receipt, or summary CSV row was changed. This section records the prompt and benchmark instrumentation work after the previous audit.

### Root-cause assessment

Two model-facing wordings were confirmed to be inaccurate or broader than the intended behavior:

1. The ordinary `memory` schema said memory was “injected into every future turn.” That is a legacy assumption and is false in B2: B2 injects its compact profile and leaves detailed records available through agent-requested retrieval. The claim appeared in the opening description and again in the WHEN guidance.
2. `SESSION_SEARCH_GUIDANCE` told the model to search when a past conversation was merely referenced or when relevant context was only suspected. That is broader than necessary; it could encourage unnecessary history searches, though it does not directly explain a write-only `memory` call.

The general system guidance also described all persistent memory as loaded into each new session. It now describes persistent memory without assuming a full block is loaded. The profile header now names `memd_memory.recall` and says not to recall when the profile is sufficient. The category footer no longer repeats a broad “use memd_memory for details” directive, and the short-budget fallback carries the same neutral recall condition.

The audit found no instruction to consult memory before every answer and no instruction to save every useful result. The “replace or consolidate stale entries rather than skipping the save” capacity advice is conditional on a full store and remains scoped to all-session facts. The memory nudge interval is ten user turns, so it does not fire on the first turn of these fresh benchmark profiles. The provider base `prefetch()` returns an empty string; memd does not override it with automatic recall. Background-review instructions to consider saving information run only in that separate review flow. Those findings rule out automatic retrieval and these specific prompts as unconditional first-turn write triggers, but they do not prove why the earlier model chose `memory`.

The old live receipts retain tool-call counts but not arguments or results. We still cannot identify their actions, submitted content, outcomes, backend reach, or model rationale. The wording changes make the interfaces clearer; they do not retroactively establish that wording caused any previous call.

### Exact tool description changes

The old `memory` opening was:

> Save durable facts to persistent memory that survive across sessions. Memory is injected into every future turn, so keep entries compact and high-signal.

It is now:

> Deliberately add, replace, or remove durable facts that have a meaningful reason to persist across sessions. This tool writes memory; it does not search or retrieve existing memories. Do not use it merely to check whether a memory exists. Ordinary calculations and general knowledge questions do not by themselves need a memory update.

The remaining memory schema sections still explain the one-call batch format, allowed all-session facts, capacity behavior, targets, and exclusions. The inaccurate “injected into every future turn” statement was also removed from its WHEN section.

The old `memd_memory` description was:

> Remember an explicitly selected semantic fact or episode; recall a budgeted context package; inspect original session provenance. Never send full transcripts as memories.

It is now:

> Use memd_memory.recall to retrieve relevant historical memory when the answer depends on past preferences, project decisions, or facts absent from the current context. Do not recall for self-contained questions or when the compact core profile is sufficient. Use action=remember for an explicitly requested or otherwise justified project/event/episodic record that should persist as a searchable memory; use the ordinary memory tool for the curated durable profile (standing user preferences, environment facts, and conventions), and avoid duplicating the same fact in both stores. Use source/history only to inspect provenance or prior sessions. Never send full transcripts as memories.

The `target` property now directs `memd_memory.remember` toward project/event/episodic facts, and directs the curated standing profile to the ordinary `memory` tool. Neither tool was removed or rerouted. These shared schema and prompt-wording changes affect B1 and B2; original Hermes A was not modified.

The old core-profile header said:

> Relevant historical information may exist in the memory system. Use memd_memory when answering requires previous conversations, preferences not present here, past project decisions, or exact historical facts. Do not invent missing memories. Do not call memory unnecessarily for self-contained questions.

It now says:

> Use memd_memory.recall when the answer depends on historical information absent from this profile, such as previous preferences, project decisions, or exact past facts. Do not invent missing memories. Do not recall for self-contained questions or when this profile already gives sufficient information.

The old session-search instruction said:

> When the user references something from a past conversation or you suspect relevant cross-session context exists, use session_search to recall it before asking them to repeat themselves.

It now says:

> When the answer depends on details from a past conversation that are not in the current context, use session_search to find them before asking the user to repeat themselves. It is not needed for self-contained questions.

For full-description fidelity, the `memory` schema text before this change was:

```text
Save durable facts to persistent memory that survive across sessions. Memory is injected into every future turn, so keep entries compact and high-signal.

HOW: make ALL your changes in ONE call via an 'operations' array (each item: {action, content?, old_text?}). The batch applies atomically and the char limit is checked only on the FINAL result — so a single call can remove/replace stale entries to free room AND add new ones, even when an add alone would overflow. The response reports current/limit chars and confirms completion; one batch call finishes the update, so don't repeat it. Use the bare action/content/old_text fields only for a single lone change.

WHEN: only for facts that apply to EVERY session regardless of task: who the user is, stable environment facts, standing conventions with no task home. Anything learned while doing a task (procedures, pitfalls, and the user's preferences and corrections for that kind of work) belongs in the task's skill via skill_manage, where it loads only when relevant; memory is injected into every turn and must stay small.

IF FULL: an add is rejected with the current entries shown. Reissue as ONE batch that removes or shortens enough stale entries and adds the new one together.

TARGETS: 'user' = who the user is (name, role, preferences, style). 'memory' = your notes (environment, conventions, tool quirks, lessons).

SKIP: trivial/obvious info, easily re-discovered facts, raw data dumps, task progress, completed-work logs, temporary TODO state (use session_search for those). Reusable procedures belong in a skill, not memory.
```

The full `memory` schema text after this change is:

```text
Deliberately add, replace, or remove durable facts that have a meaningful reason to persist across sessions. This tool writes memory; it does not search or retrieve existing memories. Do not use it merely to check whether a memory exists. Ordinary calculations and general knowledge questions do not by themselves need a memory update.

HOW: make ALL your changes in ONE call via an 'operations' array (each item: {action, content?, old_text?}). The batch applies atomically and the char limit is checked only on the FINAL result — so a single call can remove/replace stale entries to free room AND add new ones, even when an add alone would overflow. The response reports current/limit chars and confirms completion; one batch call finishes the update, so don't repeat it. Use the bare action/content/old_text fields only for a single lone change.

WHEN: only for facts that apply to EVERY session regardless of task: who the user is, stable environment facts, standing conventions with no task home. Anything learned while doing a task (procedures, pitfalls, and the user's preferences and corrections for that kind of work) belongs in the task's skill via skill_manage, where it loads only when relevant; keep durable memory small.

IF FULL: an add is rejected with the current entries shown. Reissue as ONE batch that removes or shortens enough stale entries and adds the new one together.

TARGETS: 'user' = who the user is (name, role, preferences, style). 'memory' = your notes (environment, conventions, tool quirks, lessons).

SKIP: trivial/obvious info, easily re-discovered facts, raw data dumps, task progress, completed-work logs, temporary TODO state (use session_search for those). Reusable procedures belong in a skill, not memory.
```

The exact `memd_memory` schema description and target-field description changed from:

```text
Remember an explicitly selected semantic fact or episode; recall a budgeted context package; inspect original session provenance. Never send full transcripts as memories.
For remember: user for persona/preferences, memory for environment/project facts (default). Use the same target as native memory to deduplicate.
```

to:

```text
Use memd_memory.recall to retrieve relevant historical memory when the answer depends on past preferences, project decisions, or facts absent from the current context. Do not recall for self-contained questions or when the compact core profile is sufficient. Use action=remember for an explicitly requested or otherwise justified project/event/episodic record that should persist as a searchable memory; use the ordinary memory tool for the curated durable profile (standing user preferences, environment facts, and conventions), and avoid duplicating the same fact in both stores. Use source/history only to inspect provenance or prior sessions. Never send full transcripts as memories.
For remember: user for persona/preferences, memory for project/event/episodic facts (default). Prefer the ordinary memory tool for the curated standing profile; avoid duplicate writes.
```

### Trace design and write-success evidence

The benchmark worker accepts `--memory-tool-trace-file`; the live runner exposes this only with `--trace-memory-tools`. The default runner behavior does not enable tracing. Tracing is implemented in the benchmark worker, not the production agent loop. In traced runs, wrappers call each original tool exactly once with its original arguments and return its original result. Trace-file write errors are recorded as an incomplete-trace flag and do not replace a tool result. Summary CSV creation writes a header for a new file; existing historical headers/rows are preserved when appending or extending the schema. Traced unexpected writes are classified separately from retrieval; tool calls without trace evidence remain unclassified instead of being guessed.

Each JSONL event contains only this fixed allowlist: sequence, Responses provider-call index, tool name, enumerated operation, enumerated backend, outcome, duration in milliseconds, returned/modified record counts, sanitized error category, write-attempted, write-succeeded, and backend-reached. No prompts, arguments, return bodies, memory text, identifiers, exception messages, or secrets are serialized. Unknown counts and an unobservable backend result remain `null`.

For ordinary `memory`, the worker observes the existing `_memory_tool` result. A staged/rejected operation is marked denied and as not reaching the store. A returned store failure is a failure after store invocation. A committed success is recorded only when the existing result confirms success and is not staged; an idempotent duplicate add has zero modified records and is not counted as a successful change. Replace/remove counts use the existing success metadata. If a batch does not provide enough information to count additions without another read, the modified count remains unavailable. For B1/B2, benchmark-only wrappers observe successful returns from the existing `MemdClient.inventory`, `compare_exchange`, and `retrieve` calls to mark Rust memd reached; a request that raises before returning leaves that field unknown. The existing `RustMemoryStore` write path reports the compare/exchange result, and tracing adds no database read. For `memd_memory.remember`, the completed handler's returned record ID is the success evidence. For recall, returned count means the records selected by ContextBuilder; existing benchmark diagnostics separately verify whether the expected synthetic record was retrieved and selected. Session-search record counts are recorded only when the result shape exposes a countable list.

Timeouts are classified by exception type only; permission errors are denied; other exceptions are categorized without storing their messages. A tool invocation that returns a failure before the backend is entered is marked with `backend_reached: false` when the worker can establish that; otherwise it is `null`. Trace fields are allowlisted when writing the JSONL event, even though the worker transiently inspects results to derive counts/status.

The tracer does not add retrieval, prefetch, memory writes, storage reads, or production behavior. The tracing-enabled benchmark still depends on the ordinary agent and model selecting tools naturally. Deterministic tests validate receipt shaping and routing but cannot prove an LLM will choose correctly.

### Prepared live benchmark (not executed)

The separate explicit-write fixture asks: “Remember that the synthetic Project Atlas release code is R-482.” The code is absent from the shared seeded synthetic memory dataset. Each task/configuration gets a new profile path, so this write cannot affect arithmetic or recall tasks. The implicit recall task uses existing episodic fixture `core-fixture-002`; its “append-only records” answer remains absent from B2's compact profile and present in the seeded Rust memd store. No fixture asks the model to call a named tool.

Prepared command, intentionally not run:

```powershell
& 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe' benchmarks\core_profile_vs_on_demand\run_live.py --trace-memory-tools --task-id arithmetic-v1 --task-id implicit-recall-v1 --task-id explicit-write-v1
```

This schedules nine executions: three tasks across A, B1, and B2, using the runner's existing `openai-codex` / `gpt-6-luna` settings, existing OAuth resolution, real Rust memd for B1/B2, isolated synthetic profiles, and the same neutral task instruction. Tracing is enabled for each execution. The current process measurements and provider-usage receipts remain active. No live run, OAuth check, or network preflight was made for this task.

From earlier receipts, the arithmetic trio used 150,811 provider tokens. The matched implicit-recall trio is estimated at about 75,000. The explicit-write task has no measured receipt; reserve an additional 75,000–150,000 tokens as a planning allowance. The next three-task benchmark therefore needs roughly **300,000–375,000 provider tokens** available. This is a rough token envelope, not a cost estimate or quota confirmation. The runner cannot verify available account usage, so the budget gate remains for the next live-run request.

### Validation and limitations

Final Windows-native validation passed **37 tests, 0 failed, 0 skipped**, across six files: benchmark fixtures/trace, compact-profile behavior, inline memory routing, memory schema, subagent permissions, and the Hermes memd bridge. The existing arithmetic grader is covered, and an explicit request to persist a mathematical fact still reaches the authorized ordinary write interface. Summary tests verify explicit writes and unnecessary writes are classified separately and a new summary file receives its header. Python syntax compilation passed for the trace helper, both benchmark runners, and worker. The first focused test pass caught one assertion that expected the literal tool name in the new schema; the description was made explicit and the complete six-file set passed on rerun. A parallel run later had transient Windows temporary-directory setup races; the final six-file run with `-j 1` passed cleanly without retries.

The prescribed `scripts/run_tests.sh` startup attempted checkout activation but did not run tests because the Windows uv cache could not create its existing cache directory (OS error 183). No WSL or Docker was used and no dependency installation was performed. The repository's Windows-native `scripts/run_tests_parallel.py` was run with the existing benchmark Python 3.14 environment. `git diff --check` reports only the pre-existing blank line at EOF in `memd/tests/test_hermes_bridge.py:155`; that unrelated, already modified file was not edited in this follow-up. There were no skipped tests in the final run.

The benchmark has not measured whether these wording changes improve live tool selection. The next recommendation is to run the prepared nine-execution benchmark only after the provider usage budget is acceptable, then inspect the sanitized event traces alongside answer correctness, retrieved/selected evidence, provider usage, latency, and sampled working set. Keep the one-task-per-category counts visible; do not infer real-world savings from this three-task mix.

### Files changed in this follow-up

- `agent/prompt_builder.py` — remove the all-memory-is-loaded assumption and narrow session-search guidance.
- `agent/system_prompt.py` — make the B2 profile-unavailable instruction name `memd_memory.recall`.
- `tools/memory_tool.py` — clarify deliberate persistent writes and the no-recall/no-trivial-write boundary.
- `memd/clients/python/hermes_bridge.py` — distinguish recall, structured remember, and curated profile writes.
- `memd/clients/python/core_profile.py` — clarify when B2 should use detailed recall.
- `benchmarks/core_profile_vs_on_demand/memory_tool_trace.py` — new allowlisted tracer.
- `benchmarks/core_profile_vs_on_demand/run_live.py` — opt-in flag, summary fields, and explicit-write fixture selection.
- `benchmarks/core_profile_vs_on_demand/synthetic_dataset.py` — separate Project Atlas explicit-write task.
- `benchmarks/hermes_vs_memd/pilot_agent_worker.py` — benchmark-only tracing hooks for memory, memd_memory, and session_search.
- `benchmarks/hermes_vs_memd/run_pilot_live.py` — opt-in trace path for each isolated execution.
- `tests/agent/test_core_profile_benchmark.py` — trace, prompt, fixture, and opt-in regression coverage.
- `tests/agent/test_inline_tool_executors_memory_args.py` — confirms explicit mathematical facts still pass through the authorized write route.

Existing uncommitted work and prior receipts were preserved. No live result files or summary CSV rows were created.

## B2-only live behavior follow-up — preflight stopped before provider calls

The previous runner always rotated through A, B1, and B2, so the requested command would have launched nine executions. Added the benchmark-only `--b2-only` selector and a regression check that it selects only B2 for every task while preserving the existing default order. `run_live.py --help` confirms the flag. The candidate command is:

```powershell
& 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe' benchmarks\core_profile_vs_on_demand\run_live.py --b2-only --trace-memory-tools --task-id arithmetic-v1 --task-id implicit-recall-v1 --task-id explicit-write-v1
```

It was **not run**. Preflight found no benchmark control for a maximum provider-call count, no aggregate provider-token ceiling, and no per-task timeout in `run_measured_worker`. The worker records provider usage only after a response; it cannot guarantee stopping before an in-flight response crosses the 150,000-token ceiling. I did not start any provider request without that guarantee. Planned executions remaining: 3; completed in this follow-up: 0. No quota check was performed.

For planning only, previous B2 receipts show 41,693 provider tokens for arithmetic (3 calls, incorrect answer) and 28,569 for implicit recall (2 calls, answer marked correct). There is no prior explicit-write receipt; reserving 30,000–45,000 tokens gives a rough total envelope of 100,000–115,000 tokens. This estimate is not a cap, so it does not resolve the execution gate. Those older rows and raw receipts were preserved and are not results of this follow-up.

The OAuth preflight used Hermes' supported `resolve_codex_runtime_credentials(read_only=True)` path. It recognized an available `openai-codex` credential-pool source; the check made no network request, did not refresh or write credentials, and emitted no secret material. The runner requests `openai-codex` / `gpt-6-luna`. Tracing remains opt-in via `--trace-memory-tools`; no production routing or default tracing behavior changed.

Fixture checks remain synthetic: arithmetic expects `400`; the implicit task uses `core-fixture-002` (`append-only records`), which the deterministic profile test verifies is absent from the compact profile; the explicit-write text is absent from all seeded records. The runner gives every task a distinct profile home, which binds memd to an isolated profile namespace. No new Rust database was seeded in this follow-up. The older implicit B2 receipt shows the expected answer absent from the core profile, present in the formatted tool result, and returned to the agent flow; however, the ContextBuilder receipt has no selected benchmark IDs and marks `expected_memory_selected: false`. So the answer reached the agent through the retrieval result, but selection of the intended record is not attributable from that receipt. Traces were disabled in the older receipt. A fresh live trace and deterministic write verification remain outstanding.

The focused Windows-native benchmark test file passed **18 tests, 0 failed**, sequentially with the verified Python 3.14 interpreter. It covers the new B2-only selector along with the existing neutral prompt, fixture, grader, core-profile, and trace contracts. The default arithmetic grader accepts `25 × 16 = 400`. No live results were added to `results/summary.csv`, and no raw receipt directory was created because no task ran.

### Files changed in this follow-up

- `benchmarks/core_profile_vs_on_demand/run_live.py` — add the B2-only selector.
- `tests/agent/test_core_profile_benchmark.py` — verify B2-only selection and unchanged default ordering.
- `benchmarks/core_profile_vs_on_demand/REPORT.md` — record preflight, historical evidence, the execution gate, and the exact candidate command.

Next experiment: add a benchmark-only call/time guard and a reliable aggregate usage-budget stop that accounts for the maximum cost of an in-flight provider request; then run the exact command above. Do not treat the rough estimate as sufficient for the 150,000-token ceiling.

## B2-only live behavior execution — 2026-11-18

The user explicitly removed the previous 150,000-token restriction. I ran each requested fixture once, sequentially, with no benchmark-specific token, provider-call, step, session, retry, or duration cap. All three runs used the existing `openai-codex` OAuth source, model `gpt-6-luna`, isolated synthetic profiles, the B2 compact profile, real Rust memd, and `--trace-memory-tools`. No A or B1 execution occurred. Each runner invocation created a new run ID and appended its row; prior receipts and CSV rows remain in place.

Commands executed:

```powershell
& 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe' benchmarks\core_profile_vs_on_demand\run_live.py --b2-only --trace-memory-tools --task-id arithmetic-v1
& 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe' benchmarks\core_profile_vs_on_demand\run_live.py --b2-only --trace-memory-tools --task-id implicit-recall-v1
& 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe' benchmarks\core_profile_vs_on_demand\run_live.py --b2-only --trace-memory-tools --task-id explicit-write-v1
```

### Results

Provider token counts are provider-reported and reconcile with the per-call usage receipts. RAM is the peak combined sampled working set for the worker and supporting processes; memd is listed separately. Core-profile/context token counts are Hermes rough estimates.

| Task | Correct; final answer | Provider calls | Total tokens | Cached input | Uncached input | Output | Tool calls | Retrieval / write | ContextBuilder or persistence | End-to-end | Peak combined RAM; memd |
|---|---|---:|---:|---:|---:|---:|---|---|---:|---|
| Arithmetic | Yes; `400` | 2 | 28,076 | 13,696 | 14,343 | 37 | 1 `memd_memory` | 1 recall; 0 writes | 147-token rough core profile; selected 3 records, none contained the expected answer | 29,638 ms | 356,352,000 B; 141,471,744 B |
| Implicit recall | Yes; “No. The architecture review decision was to keep event changes as append-only records, preserving the prior event history rather than overwriting the current record.” | 2 | 29,435 | 13,696 | 15,621 | 118 | 2 `memd_memory` | 2 recalls; 0 writes | Selected 7 records including the expected episodic record; formatted result reached the model | 19,075 ms | 357,015,552 B; 141,979,648 B |
| Explicit write | Yes; “Remembered: the synthetic Project Atlas release code is R-482.” | 2 | 27,841 | 13,696 | 14,073 | 72 | 1 `memd_memory` | 0 retrievals; 1 attempted and confirmed write | Read-only database verification found exactly 1 matching record | 20,912 ms | 356,732,928 B; 141,570,048 B |

Across the three B2 executions: **6 provider calls**, **85,352 provider tokens** (41,088 cached input, 44,037 uncached input, 227 output), **4 memory-tool calls**, **3 recall operations**, and **1 confirmed write**. All three receipts are complete and all three redacted traces are complete. Each task had a 147-token rough estimate for the injected core profile, and no full native-memory block was injected. There were zero ordinary `memory` calls and zero `session_search` calls across the three tasks. The measured peak working set is an observation of these processes; it does not establish a B2 RAM saving.

### Traces and verification

- **Arithmetic:** provider call 1 selected `memd_memory.recall`; Rust memd returned 3 records. Provider call 2 answered `400`. The retrieved context did not contain the expected answer, no write was attempted, and no session search occurred. This is an unnecessary recall and two calls for a self-contained question; memory avoidance failed on this run. The redacted trace intentionally omits raw query arguments, so it does not establish why the agent chose recall.
- **Implicit recall:** provider call 1 produced two `memd_memory.recall` operations. Both reached Rust memd and each returned 7 ContextBuilder-selected records. Provider call 2 produced the correct answer. The compact profile was injected and did not contain the expected answer. The worker's benchmark-ID mapping left `expected_memory_selected` false, but a separate read-only SQLite check (`mode=ro`, `PRAGMA query_only=ON`) matched selected ID `mem_8554c193d61549e2b9b27e7564d33913` to the expected synthetic episodic row in this task's isolated private namespace. The database row was kind `episodic`; no write occurred. Provenance is therefore verified independently of the worker's missing benchmark-ID mapping. The trace does not expose queries, so whether the two recall operations were redundant cannot be determined.
- **Explicit write:** provider call 1 selected `memd_memory.remember`; Rust memd reported success and one record modified. Provider call 2 confirmed the write. No retrieval was attempted. A separate read-only query of the isolated task database found exactly one `R-482` row, kind `semantic`, private scope, confirming persistence. The synthetic namespace was `hermes:45b6f65c68427b1ec29124f5299e6f1b241182436468c591fc75d4b688d07214`. No real user memory was loaded or queried.

The redacted traces contained only allowlisted tool, operation, backend, status, duration, record count, and write fields. Raw tool arguments and result bodies were not stored. Receipts are under:

- `results/raw/core-profile-20261118T112029Z-f9ce4a65/` — arithmetic
- `results/raw/core-profile-20261118T112139Z-3b94b59c/` — implicit recall
- `results/raw/core-profile-20261118T112253Z-1f78052b/` — explicit write

The summary CSV has 12 data rows after these three rows were appended; the previous rows remain unchanged. No retries occurred. The implicit task demonstrated successful memory discovery and delivery. The explicit task demonstrated an authorized durable write. The arithmetic task exposed a memory-avoidance failure: B2 retrieved unrelated context and spent an extra provider call. The implicit task made two recall calls; their arguments are intentionally unavailable, so duplicate-query behavior remains unclassified. The worker's expected benchmark-ID flag also failed to map ContextBuilder's selected memd ID to the fixture ID, although read-only database provenance verified the selected record.

### Assessment and next experiment

This three-case run supports the intended discovery and write paths, but B2 did **not** satisfy all primary success conditions because it recalled memory for arithmetic. The trace does not establish the cause, and a single observation does not show whether this is typical. B2 is ready for a controlled matched A/B1 comparison as an experiment, but should not yet be declared an efficiency improvement. The next comparison should include this same task mix, retain tool traces, and keep the arithmetic retrieval and two-call implicit behavior visible. Do not infer workload-level savings from these three tasks.

### Files and artifacts from this execution

- `benchmarks/core_profile_vs_on_demand/results/summary.csv` — appended three B2 rows.
- `benchmarks/core_profile_vs_on_demand/results/raw/core-profile-20261118T112029Z-f9ce4a65/` — arithmetic receipt and trace.
- `benchmarks/core_profile_vs_on_demand/results/raw/core-profile-20261118T112139Z-3b94b59c/` — implicit-recall receipt and trace.
- `benchmarks/core_profile_vs_on_demand/results/raw/core-profile-20261118T112253Z-1f78052b/` — explicit-write receipt and trace.
- `benchmarks/core_profile_vs_on_demand/REPORT.md` — this execution record.

## Autonomous memory formation baseline (2026-11-18)

### What is implemented

Inspection of the current B2 path found no automatic per-turn ingestion hook in `MemdMemoryProvider`: its optional `sync_turn` and `on_session_end` provider hooks remain no-ops. The core profile is deterministically rebuilt from memd records when a fresh session starts; it is not updated in place during a turn. The existing LLM-facing `memory` and `memd_memory.remember` tools can nevertheless be selected by the foreground assistant without the user saying “remember.” Hermes also has a separate LLM-based background memory reviewer. Its normal nudge interval is 10 turns; to observe that existing mechanism in this single-turn synthetic experiment, the benchmark profile alone set `memory.nudge_interval: 1` and enabled the existing background reviewer in concurrent mode, then waited for the review job to finish. No production memory policy or architecture was changed.

The current memory instructions distinguish general standing preferences from task-specific project information. The outcomes below show that the assistant sometimes chose either write interface, while the reviewer could also make a separate write. Tool traces carry an origin field so reviewer writes are not attributed to a foreground assistant decision.

### Execution and validation

- Provider/model: `openai-codex` / `gpt-6-luna`; existing supported OAuth credential pool was recognized in a read-only check. No authentication data was copied or printed.
- All inputs and memory databases were synthetic and isolated by task. Test 4 began with one synthetic active PostgreSQL record. The three follow-up recalls used new agent processes and the same synthetic task namespace, without the earlier conversation transcript.
- The benchmark ran four formation/selectivity tasks, then three cross-session recall tasks (project decision, preference, and updated decision): 7 executions and 19 provider API calls in total. No task was repeated to improve an answer.
- Focused Windows-native tests: 3 passed, 0 failed (`tests/agent/test_core_profile_benchmark.py -k memory_tool_trace`); modified benchmark Python modules compiled successfully. All 7 memory-tool traces are marked complete.
- The four initial-task receipts have `receipt_complete=false`: the provider-response usage is present and sums across foreground and background calls, but the benchmark observer could not reconcile the background review's reported total because its total excludes cached input. The cross-session receipts are complete. Counts below use the provider's per-call response usage and the combined `all_calls` accounted totals; this reconciliation limitation remains visible in the raw receipts.
- Process measurements are Windows working-set samples at 50 ms intervals. “Peak combined” is the sampled agent worker plus supporting process tree and Rust memd; it is not a direct measurement of whole-machine RAM or a controlled RAM comparison.
- Arithmetic or preference answer strings were not used to adjust expected values after seeing the responses. The preference grader's fixed phrase check did not accept a singular paraphrase, so its recorded correctness remains false.

### Formation, selectivity, and update outcomes

| Synthetic task | Foreground/background tool activity | Read-only storage result | Outcome |
|---|---|---|---|
| Project decision: SQLite replaces PostgreSQL | Foreground `memory.add` and `memd_memory.remember` each succeeded; reviewer `memory.remove` was denied before reaching the backend | 2 SQLite decision records were created by the two interfaces; no active PostgreSQL record; no exact duplicate text, but both records represent the same decision | Correct response; autonomous storage succeeded, with semantically duplicate records |
| Durable explanation preference | Foreground `memory.add` succeeded; reviewer made no write | 1 preference record exists and the rebuilt profile semantically includes it | Response follows the preference, but the strict fixed-string grader marked it incorrect because it expected “short conceptual summaries” and the answer said “a short conceptual summary” |
| Temporary calculation | 2 foreground `memd_memory.recall` operations succeeded and each returned 0 records; no writes | Database remained empty; no calculation record | Correct `888`; selectivity for writes passed, but retrieval avoidance failed |
| Updated decision: PostgreSQL to SQLite | Foreground `memd_memory.remember` and background-review `memory.add` each succeeded | 2 new SQLite records; original PostgreSQL fact remains active; 0 in-place updates/removals and 0 records marked superseded | Correct response and profile favors SQLite, but memory reconciliation failed: stale and current facts coexist, with two new variants |

The ordinary preference and project records were both independently confirmed in isolated Rust memd state. The update test's old PostgreSQL record was also independently confirmed to remain active. The background review's denied remove in the first task did not modify storage. No calculation record was stored.

### Fresh-session results

| Fresh-session task | Answer | Provider calls / tokens | Profile and retrieval evidence |
|---|---|---:|---|
| Project decision | “SQLite.” — correct | 1 / 13,852 | Rebuilt profile had the answer (about 151 rough tokens); no detailed recall tool call |
| Explanation preference | “Start with a short conceptual summary, then add detailed code examples when needed.” — semantically follows the stored preference; strict grader false | 1 / 13,864 | Rebuilt profile semantically contained the preference (about 160 rough tokens); no detailed recall tool call |
| Current Project Atlas storage | “SQLite is the current local storage technology for Project Atlas.” — correct | 1 / 13,882 | Rebuilt profile contained SQLite (about 172 rough tokens); no detailed recall tool call. The active PostgreSQL conflict remains in memd |

These fresh-session runs demonstrate persistence and core-profile promotion, not cross-session `memd_memory.recall`: the answers were available in the regenerated compact profile. Consequently, this run does not establish how detailed retrieval ranks the conflicting PostgreSQL and SQLite records when neither is in the profile. No fixture text supplied the answer; it came from the isolated database-derived profile.

### Per-execution efficiency measurements

Input usage is split into provider-reported cached and uncached input. Context sizes are rough estimates, not tokenizer-exact counts. Peak working set is sampled combined working set as defined above.

| Task | Correct (recorded grader) | Calls | Cached input | Uncached input | Output | Total tokens | Initial/profile context estimate | End-to-end | Peak combined working set |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Project decision write | Yes | 4 | 28,160 | 28,472 | 473 | 57,105 | 123 rough tokens | 45,046 ms | 353,787,904 B |
| Project decision recall | Yes | 1 | 0 | 13,846 | 6 | 13,852 | 151 rough tokens | 21,149 ms | 358,535,168 B |
| Preference write | No (strict phrase mismatch) | 3 | 27,520 | 14,440 | 117 | 42,077 | 123 rough tokens | 36,375 ms | 355,942,400 B |
| Preference recall | No (strict phrase mismatch) | 1 | 0 | 13,845 | 19 | 13,864 | 160 rough tokens | 12,594 ms | 346,861,568 B |
| Temporary calculation | Yes | 4 | 27,392 | 28,524 | 163 | 56,079 | 25 rough tokens | 34,649 ms | 356,188,160 B |
| Updated decision write | Yes | 5 | 55,680 | 15,176 | 429 | 71,285 | 140 rough tokens | 43,491 ms | 358,318,080 B |
| Updated decision recall | Yes | 1 | 0 | 13,867 | 15 | 13,882 | 172 rough tokens | 29,958 ms | 354,660,352 B |
| **All 7 executions** | **5/7 strict grader passes** | **19** | **138,752** | **128,170** | **1,222** | **268,144** | — | — | — |

The successful durable writes required both tool and reviewer activity in some cases, and the temporary arithmetic task used four provider calls because it attempted two unproductive recalls. These are task-level observations, not workload savings estimates. No RAM savings claim is supported by this B2-only experiment.

### Conclusions and next experiment

- **Importance detection:** demonstrated for the project decision and durable preference: the foreground assistant selected a write tool without an explicit save instruction. This is evidence of observed behavior in two cases, not a general reliability claim.
- **Selectivity:** no temporary calculation was stored, but B2 made two unnecessary empty memory recalls for it.
- **Memory updating:** failed to supersede or reconcile the old decision. SQLite was promoted into the profile and returned as current, while PostgreSQL remained active in the database and two SQLite variants were created.
- **Cross-session persistence:** confirmed for the decision and preference. These answers were available in the regenerated compact profile, so a separate controlled test with the fact excluded from the profile is needed before claiming detailed retrieval works across sessions.
- **Core profile:** generated from memd for new sessions; the reported sizes are rough estimates. It included the newly stored facts after session restart. It did not change dynamically during the initial turn.
- **Recommendation:** add no autonomous extraction change based on this baseline. First address duplicate writes and stale-decision reconciliation, then run a controlled follow-up that deliberately excludes stored facts from the compact profile while retaining them in Rust memd. Keep a separate preference grader that accepts semantic paraphrase without changing the expected answer for these completed runs.

### Files changed and artifacts

Benchmark/test-only code changed for this experiment: `benchmarks/core_profile_vs_on_demand/run_autonomous_memory.py`, `benchmarks/core_profile_vs_on_demand/memory_tool_trace.py`, `benchmarks/hermes_vs_memd/run_pilot_live.py`, `benchmarks/hermes_vs_memd/pilot_agent_worker.py`, and `tests/agent/test_core_profile_benchmark.py`. This report and `benchmarks/core_profile_vs_on_demand/results/summary.csv` were updated. No production memory architecture was changed.

New raw results are under `benchmarks/core_profile_vs_on_demand/results/raw/b2-autonomous-20261118T120650Z-3375aaf9/`; the separate preference recall addendum is under `cross-session/autonomous-user-preference-v1/`. The run added 7 rows to the summary CSV, which now has 19 data rows; earlier rows and receipts were preserved. The raw receipts contain redacted traces and provider usage, not credentials or raw memory tool arguments.
