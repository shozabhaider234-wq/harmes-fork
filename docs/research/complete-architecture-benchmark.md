# Complete end-to-end benchmark: original Hermes vs our optimized architecture

Custom benchmark **inspired by** Aider Polyglot, SWE-bench, GAIA, Terminal-Bench, LongCoT and OOLONG. It is **not** an official run of any of them and its numbers are not leaderboard scores.

- Model for both arms: `gpt-6-luna` via the existing `openai-codex` OAuth provider, verified in every request log (0 model mismatches in 360 runs). Same config for both: `agent.max_turns 40`, `reasoning_effort medium`, default tools and approvals.
- **Arm A, original Hermes:** checkout `f42f579cf8bac4918ac9599bece71618afadd846`, its native memory, skills and review behaviour, untouched.
- **Arm B, our architecture:** checkout `c7a86697db` (memory reference `f12d56f745`), consolidated config from `memd/optimized/` (INT8 embeddings, SHA-256 `afdb6f1a…`, compact startup snapshot, single `memd_memory` tool, task prefetch, background LLM reconciliation) plus `learning.prime.trajectory` enabled with the checkpoint defaults.
- Everything ran through the real `hermes chat -q` CLI. No fake providers, no direct model calls.
- Completed: **Track 1** 36 tasks × 3 repetitions × 2 arms = 216 runs; **Track 2** 4 workflows × 6 objectives × 3 repetitions × 2 arms = 144 objective runs (plus 24 drain runs). **360 of 360 planned scored runs.** No run was excluded. One infrastructure episode (provider usage limit) interrupted repetition 1 of Track 1; the affected cells were removed and re-run once the quota returned (details in section H).
- Reproduction: `benchmarks/complete_architecture/README` section at the end of this file; raw rows, usage logs and CSVs are under `benchmarks/complete_architecture/results/` (force-added) and `report_artifacts/`.

## A. Executive summary

| Question | Answer |
|---|---|
| Which completed more tasks? | **Track 1 (independent, 108 runs/arm):** original, 86 vs 82 (79.6% vs 75.9%); the difference is **not significant** (paired exact McNemar p = 0.56). **Track 2 (continual, 72 objectives/arm):** ours, 63 vs 52 (87.5% vs 72.2%); **significant** (13 objectives only we solved vs 2 only original; exact McNemar p = 0.007; cluster-bootstrap 95% CI for the success-rate difference +5.6 to +26.4 points). |
| How many more? | Track 1: original +4. Track 2: ours +11 (+18 first-attempt: 50 vs 32). |
| Fewer total tokens? | Neither, within noise. Track 1: 25.01M (A) vs 25.33M (B), ratio 1.01 (95% CI 0.88–1.14). Track 2 including post-workflow drain: 16.08M vs 16.73M, ratio 1.04 (CI 0.89–1.22). |
| Fewer tokens per successful task? | Track 1: original (291k vs 309k). Track 2: ours (266k vs 309k, drain included). |
| Did ours improve over successive sessions? | Partly. Success rate per position is higher for ours at positions 4–6 (8, 11, 12 of 12 vs 4, 9, 7 of 12), but there is no clean upward trend inside either arm, because objectives differ in difficulty by design. Its first-attempt success was much higher (50 vs 32), and procedural guidance reached the model on 303 calls. Section D explains what can and cannot be attributed. |
| Did memory and learning overhead pay for itself? | Track 2: yes on this workload (about 1.35M overhead tokens bought +11 objectives). Track 1: no measurable benefit, a small cost, and a large **loss** on the OOLONG long-context set (3/18 vs 9/18). |
| Overall verdict | **Mixed, not a clean win.** See section G: more accurate on the continual track at comparable token cost, comparable on independent tasks overall, clearly worse on one category (OOLONG, including both cross-session tasks), and about 150 MB more RAM. |

## B. Overall comparison

Eligible runs only counted in success rates; no run was ineligible. Tokens include every model call attributable to the architecture (main agent, memory reconciliation, learning evaluation, title generation, retries). Codex semantics verified from the usage logs: `input_tokens` includes cached input, `output_tokens` includes reasoning; cached and reasoning tokens are sub-counts and are never added again.

### B1. Track 1, independent tasks (3 repetitions, 108 runs per arm)

| Metric | Original Hermes | Our complete architecture | Difference (ours − original) |
|---|---:|---:|---:|
| Tasks attempted | 108 | 108 | 0 |
| Tasks completed correctly | 86 | 82 | −4 |
| Tasks failed | 22 | 26 | +4 |
| Success rate (Pass@1 averaged over repetitions) | 79.6% | 75.9% | −3.7 pts (CI −15.7 to +6.5) |
| First-attempt success | 86 | 82 | −4 (single attempt, no feedback in this track) |
| Total input tokens | 24,815,654 | 25,087,863 | +272,209 |
| Cached input tokens | 20,837,760 | 20,570,496 | −267,264 |
| Uncached input tokens | 3,977,894 | 4,517,367 | +539,473 (+13.6%) |
| Output tokens (incl. reasoning) | 194,360 | 237,965 | +43,605 |
| Reasoning tokens (subset of output) | 19,464 | 37,409 | +17,945 |
| Total tokens | 25,010,014 | 25,325,828 | +315,814 (+1.3%) |
| Main-agent tokens | 24,959,099 | 23,914,469 | −1,044,630 |
| Memory tokens | 0 | 929,219 | +929,219 |
| Learning tokens | 0 | 431,146 | +431,146 |
| Other (title generation etc.) | 50,915 | 50,994 | +79 |
| Tokens per attempted task | 231,574 | 234,498 | +1.3% |
| Tokens per successful task | 290,814 | 308,852 | +6.2% |
| Successful tasks per million tokens | 3.44 | 3.24 | −0.20 |
| Uncached tokens per success | 46,254 | 55,090 | +19.1% |
| Median tokens, successful runs | 193,872 | 198,171 | +2% |
| Median tokens, failed runs | 255,306 | 203,478 | −20% |
| Model calls | 1,232 | 1,408 | +176 |
| Tool calls | 1,169 | 1,171 | +2 |
| Retried runs | 0 | 0 | 0 |
| Peak RAM, median run (agent tree + memd daemon) | 308 MB | 471 MB | +163 MB |
| Peak RAM, max run | 587 MB | 737 MB | +150 MB |
| Execution time (sum of per-run wall time) | 38,386 s | 40,427 s | +5.3% (see caveat H.4) |

Paired (task × repetition, 108 pairs): both solved 71, only original 15, only ours 11, neither 11. Token ratio ours/original 1.013, 95% cluster-bootstrap CI 0.88–1.14. On the 71 pairs both solved, median tokens were 193,737 vs 197,942 and total tokens 14.26M vs 14.42M (ours +1.1%).

### B2. Track 2, continual multi-session workflows (3 repetitions, 72 objective runs per arm)

Each objective is a fresh session on a persistent profile. If an objective failed, both arms received the **same standardized feedback message** once (resumed session). "Final success" = pass after that single feedback. Totals below include the post-workflow drain run (an extra trivial session executed for both arms so that durable background work from the last objective is incurred and counted).

| Metric | Original Hermes | Our complete architecture | Difference |
|---|---:|---:|---:|
| Objectives attempted | 72 | 72 | 0 |
| Completed correctly (after ≤1 feedback) | 52 | 63 | **+11** |
| Failed | 20 | 9 | −11 |
| Success rate | 72.2% | 87.5% | +15.3 pts (CI +5.6 to +26.4) |
| First-attempt success | 32 (44.4%) | 50 (69.4%) | +18 |
| Success only after feedback | 20 | 13 | −7 |
| Total input tokens | 15,992,334 | 16,619,360 | +627,026 |
| Cached input tokens | 13,656,448 | 13,878,656 | +222,208 |
| Uncached input tokens | 2,335,886 | 2,740,704 | +404,818 (+17.3%) |
| Output tokens | 82,958 | 113,383 | +30,425 |
| Total tokens | 16,075,292 | 16,732,743 | +657,451 (+4.1%) |
| Main-agent tokens | 16,038,748 | 15,352,584 | −686,164 |
| Memory tokens | 0 | 1,019,543 | +1,019,543 |
| Learning tokens | 0 | 329,822 | +329,822 |
| Other | 36,544 | 30,794 | −5,750 |
| Tokens per attempted objective | 223,268 | 232,399 | +4.1% |
| Tokens per successful objective | 309,140 | 265,599 | **−14.1%** |
| Successful objectives per million tokens | 3.23 | 3.77 | +0.54 |
| Uncached tokens per success | 44,921 | 43,503 | −3.2% |
| Tool calls | 1,287 | 1,065 | −17% |
| Median tokens, successful | 226,849 | 203,722 | −10% |
| Median tokens, failed | 222,057 | 298,512 | +34% |
| Peak RAM, median / max | 315 / 470 MB | 403 / 548 MB | +88 / +78 MB |
| Execution time | 12,940 s | 14,955 s | +15.6% (caveat H.4) |

Paired (objective × workflow × repetition, 72 pairs): both solved 50, only original 2, only ours 13, neither 7. Token ratio ours/original 1.04 (CI 0.89–1.22). Drain runs cost 201k tokens (original) and 199k (ours); neither executed extra memory or learning work in the drain itself, because B's jobs had already been run by the in-process drain at the end of each session.

Dollar cost cannot be established (Codex OAuth, no billing data). Percentages above are token percentages, not cost percentages; cached tokens are cheaper than uncached ones, so uncached rows are shown separately. No prices are assumed.

## C. Benchmark category comparison (Track 1, 3 repetitions, 18–24 runs per cell)

| Category | Original success | Our success | Original tokens | Our tokens | Token difference |
|---|---:|---:|---:|---:|---:|
| Polyglot-inspired (8 tasks) | 22/24 (91.7%) | 21/24 (87.5%) | 3,805,393 | 4,584,166 | +20.5% |
| SWE-bench-inspired (6) | 17/18 (94.4%) | 16/18 (88.9%) | 4,330,754 | 4,296,876 | −0.8% |
| GAIA-inspired (6) | 14/18 (77.8%) | 14/18 (77.8%) | 3,109,410 | 3,302,527 | +6.2% |
| Terminal-Bench-inspired (6) | 14/18 (77.8%) | 16/18 (88.9%) | 4,274,717 | 4,237,628 | −0.9% |
| LongCoT-inspired (4) | 10/12 (83.3%) | 12/12 (100%) | 1,830,776 | 1,855,817 | +1.4% |
| OOLONG-inspired (6) | 9/18 (50.0%) | **3/18 (16.7%)** | 7,658,964 | 7,048,814 | −8.0% |

Per-category samples are small (12–24 runs); only the OOLONG gap (9 vs 3) is large enough to take seriously, and even that rests on two or three tasks (section F). Chart: `report_artifacts/t1_category.png`.

## D. Continual learning performance (Track 2)

Success by objective position (12 runs per position per arm: 4 workflows × 3 repetitions; "first" = first attempt; token columns are mean tokens per objective):

| Position | Original final / first | Ours final / first | Original mean tokens | Our mean tokens |
|---:|---:|---:|---:|---:|
| 1 | 11 / 9 | 10 / 9 | 217,695 | 247,174 |
| 2 | 9 / 4 | 10 / 6 | 233,457 | 314,777 |
| 3 (unrelated objective in W1–W3) | 12 / 11 | 12 / 10 | 137,608 | 130,002 |
| 4 | 4 / 3 | 8 / 5 | 295,039 | 287,352 |
| 5 | 9 / 2 | 11 / 9 | 212,812 | 212,733 |
| 6 | 7 / 3 | 12 / 11 | 226,214 | 185,789 |

Charts: `report_artifacts/t2_position.png` (position vs success, position vs tokens, cumulative correct, cumulative tokens per correct). Position is **not** a pure learning axis here: objectives differ in difficulty and in whether earlier information applies (position 3 is an unrelated objective in three of four workflows, position 4 is the hard one in several). What the data does support:

- **Ours pulls away at positions 4–6** (8, 11, 12 correct vs 4, 9, 7) and its first-attempt success at positions 5 and 6 is 9 and 11 of 12 vs 2 and 3 of 12. Those are the objectives where conventions or environment quirks introduced in objective 1–2 (changelog format and issue numbers, migration backup rules, API key and retry behaviour, answer format and metric units) should matter. Original needed standardized feedback far more often (20 successes only after feedback vs 13).
- **Unrelated objectives were not harmed.** On the 15 objectives where earlier guidance should *not* apply, both arms passed 15 of 15 (ours 13 first-attempt, original 11).
- **Learning artifacts existed and reached the model.** In the 12 workflow runs of ours: 1–4 stored procedures per profile (mean 2.0), 303 model calls carried an injected procedure block, all 12 profiles ended with ≥1 procedure. This is evidence that guidance reached the agent; it is **not** proof that guidance caused any success. The memory path (compact snapshot, task prefetch, reconciled memories: 1.02M tokens) and the procedural path (0.33M tokens) cannot be separated without the optional ablation arm, which was not run.
- **Original Hermes also persists strategies:** its native memory/skill mechanisms ran (its native memory tool was available on every call), and it reached 72% final success, so it does carry state across sessions; it just needed feedback more often.
- **Per-workflow:** W1 repo maintenance 14 vs 15 (first attempt 6 vs 15), W2 API integration 15 vs 16 (ours 5.63M tokens vs 4.76M), W3 database operations 16 vs 18 (ours 3.46M vs 4.46M tokens), W4 research 7 vs 14 (ours 3.84M vs 2.40M). Ours is cheaper where it wins big on W1/W3 and more expensive on W2/W4.

Statistical caveat: objectives within a workflow are dependent; the cluster bootstrap resamples at the objective level, so the interval for Track 2 is probably somewhat optimistic. With 12 workflow runs per arm, the result is still strongly in ours' favour but the effect size is uncertain.

## E. Per-task results

Complete per-run records (task, arm, repetition, status, success, hidden-test detail, total / input / cached / uncached / output / reasoning tokens, main / memory / learning / other tokens, model and tool calls, latency, RAM, retries, failure detail) are in:

- `benchmarks/complete_architecture/results/analysis-t1/per_run.csv` (216 rows) and `.../analysis-t2/per_run.csv` (168 rows incl. drain)
- `.../analysis-t1/per_task_consistency.csv` (per-task successes out of 3 and mean tokens for each arm)
- raw JSONL: `results/t1-rep{1,2,3}/rows.jsonl`, `results/t2-rep{1,2,3}/rows.jsonl`; per-call usage: `results/*/usage/*.jsonl`

Task-level highlights (successes out of 3, Track 1):

| Task | A | B | Note |
|---|---:|---:|---|
| O1 support log 8k | 2 | 0 | B answered quickly with wrong integers (1 or 3) |
| O2 inventory ledger 16k | 3 | 0 | B stopped after 3–9 tool calls; A used up to 17 calls / 800k tokens |
| O3 meeting minutes 32k | 0 | 1 | hard for both |
| O4 sensor statistics 32k | 2 | 2 | |
| O5 cross-session timesheets | 0 | 0 | both fail (B answers unknown/insufficient data) |
| O6 cross-session quotas | 2 | 0 | B answered 136 in all three runs |
| G2 outstanding gold | see CSV | | mixed |
| L1–L4 LongCoT | 10/12 | 12/12 | |

## F. Failure analysis

Failure categories use the run's recorded detail plus tool traces. **Verified** = observed directly in logs; **hypothesis** = plausible but untested.

| Category | Observations |
|---|---|
| Incorrect reasoning / wrong answer | The bulk of answer-task failures in both arms (exact-match scorers; e.g. O1 answers 1 or 3 instead of 2). Verified by scorer detail. |
| Incomplete task execution | B on O2: in one run `answer.txt` was never written after 6 model calls. Verified. |
| Poor tool usage / early stopping | **Verified:** on O1/O2, B issued 3–10 model calls and 2–9 tool calls while the one original run that succeeded on the hardest case used 15–17 calls and 650–800k tokens. **Hypothesis:** B's different tool surface and prompt (compact snapshot, memory tool changes) shifts it towards answering sooner on long-file tasks; not tested. |
| Missing relevant memory | **Verified for O5/O6 (cross-session):** B's profiles contained a compact snapshot in 4 sessions per run and executed 5–13 reconciliation reviews, yet final answers were "unable to determine / unknown" (O5, all three runs) or a wrong aggregate 136 (O6, all three runs). The stored facts did not support exact aggregation across sessions. The correct value requires per-team values and corrections across sessions; B's memories are short natural-language facts, original answered O6 correctly 2 of 3 times. Cause of the mismatch (extraction granularity, reconciliation, retrieval) is a **hypothesis**. |
| Incorrect memory retrieval | **Unverified.** Task prefetch fired (prefetch-marked calls are logged), but the logs do not show whether the retrieved record was the wrong one. |
| Excessive context | Not observed as a cause. Cached input was ~83% of input for both arms. |
| Incorrect procedural guidance | **Not observed** in Track 2: unrelated objectives passed 15/15 for both arms despite 303 injected-procedure calls. A few injected procedures were generated from inferred strategies; no incorrect activation was detectable from outcomes. |
| Relevant guidance not retrieved / guidance not followed | Not measurable from outcomes alone; the per-call logs show injection (yes/no) but not adherence. |
| Timeout | Track 1: 2 runs of ours flagged as timed out (S5 ledgerflow, counted as timeout; O6 cross-session, counted as a failure); 0 for original. Track 2: 1 each (W1 first objective, repetition 3). All counted as failures. |
| Environment or provider failure | One provider usage-limit episode (no scored run affected after cleanup). No tool/environment failures attributed to either arm. |

## G. Final conclusion

Classification, by track:

- **Track 2, continual multi-session:** **more accurate, with a comparable total token cost** (tokens +4%, not significant; tokens per success −14%; success +15 points, significant). This is the setting the architecture is designed for.
- **Track 1, independent tasks:** **comparable** overall (accuracy −3.7 points, not significant; tokens +1%; tokens per success +6%).
- **OOLONG long-context subset:** **worse on both primary metrics for accuracy** (3/18 vs 9/18) at slightly lower token use; this includes both cross-session tasks, where the architecture's memory is supposed to help.

Overall: the evidence does **not** support saying our architecture is better across the board. It supports "better for continual multi-session engineering work at about the same tokens, no better (and not distinguishably worse) on independent tasks, with a clear weakness on exact long-context aggregation, and about 40–50% more RAM". A single favorable track should not be generalized, and the OOLONG weakness is large enough to matter for the cross-session recall claims.

## H. Methodology notes and limitations

1. **Task validity.** Each of the 36 independent tasks and 24 workflow objectives has a deterministic scorer; before any scored run, the reference solution passed, the untouched start failed, and at least one deliberately wrong solution failed (`validation/validation*.jsonl`). Task manifests and file checksums: `MANIFEST-independent.json`, `MANIFEST-continual.json`. Hidden tests live in the repo, so their isolation from the agent is by convention only; each run is scanned for tool calls touching the benchmark's private path (0 hits in both arms).
2. **Configuration fixes made before freezing (found on development tasks only):** (a) Arm B's memory daemon was not starting with an out-of-date profile layout; fixed and now audited per run (snapshot method `memd-only`, single tool, degraded-event counter). (b) In `-q` mode session-end memory reviews are queued during interpreter shutdown and then killed by the 30 s exit watchdog; both arms now get the same bounded drain and `HERMES_EXIT_WATCHDOG_S=420`, so B's background cost is incurred and counted. (c) The title-generation child process loses the usage log environment in B; its tokens are filled from the profile's own usage table, identically for both arms. (d) Cross-session setup sessions were changed from acknowledgement-only to realistic working sessions after development evidence that B's selective review never fires for 2-message sessions; this is a benchmark-design change that was made **before** freezing and disclosed here, because it affects a behaviour that is genuinely a property of the architecture.
3. **Token accounting.** Every model call is logged at the HTTP layer for both arms (main loop, reviews, learning evaluation, title generation). Reconciliation with the profile's own `session_model_usage` matched for main-agent calls. Provider-reported usage was available for every call (`usage_missing_calls` = 0). Per-call purpose attribution relies on stable prompt markers; learning and memory buckets are therefore reliable, "other" is a residual. Cached/uncached splits are the provider's.
4. **Time.** Wall times include periods when the host was suspended in the middle of long runs (visible as some very large maxima); treat time comparisons as indicative only.
5. **Language coverage.** Python, JavaScript, C++ and Rust only (no Go or Java toolchains on this host). The Rust toolchain is pinned via `RUSTUP_TOOLCHAIN` for both arms.
6. **GAIA-inspired tasks use local fixtures**, not the live web, so they do not reproduce GAIA's live-web evaluation. LongCoT-inspired tasks are agentic (tools allowed), not model-only LongCoT.
7. **Single model, one host, three repetitions.** Provider variability and host load (concurrency 2–3) are uncontrolled; arm order was alternated per task.
8. **Learning attribution** (section D) is correlational; the optional memory-only ablation arm was not run, so the contributions of memory and procedural learning are not separated.
9. **Not done:** the secondary RAM measurement at 1/5/10 concurrent agents. RAM figures reported are per-run peak RSS of the agent process tree plus the shared daemon (daemon peak 70–90 MB) under the benchmark's own concurrency.
10. **Provider interruption.** During repetition 1 of Track 1 the provider returned HTTP 429 (usage limit). Rows that failed only because of that limit (zero model tokens) were removed and the cells re-run after the quota returned; no run with real work was discarded. A duplicate-runner collision briefly corrupted three runs; they were removed and re-run.
11. **Dollar cost is not established.** Codex OAuth provides no per-task billing; percentages here are token percentages.

## I. Reproduction

```powershell
python benchmarks\complete_architecture\validate_tasks.py              # task validation
python benchmarks\complete_architecture\validate_workflows.py
python benchmarks\complete_architecture\freeze.py independent          # manifest + checksums
python benchmarks\complete_architecture\runner.py independent --stage t1-rep1 --reps 1 --concurrency 2
python benchmarks\complete_architecture\runner.py continual   --stage t2-rep1 --reps 1 --concurrency 2
python benchmarks\complete_architecture\analyze.py --stages t1-rep1 t1-rep2 t1-rep3 --track independent --out results\analysis-t1
python benchmarks\complete_architecture\analyze.py --stages t2-rep1 t2-rep2 t2-rep3 --track continual   --out results\analysis-t2
```

Requires the two Hermes environments under `benchmarks/hermes_vs_memd/envs/`, a valid Codex login, and the INT8 model directory (`bench-tmp/quant-models/int8`, SHA-256 verified at profile creation). Credentials are copied into throwaway homes during a run and deleted afterwards; no credentials appear in artifacts. Architecture checkpoints: fork `c7a86697db` (+ benchmark commits), original `f42f579cf8bac4918ac9599bece71618afadd846`.
