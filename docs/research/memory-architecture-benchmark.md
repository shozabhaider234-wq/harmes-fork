# Final comparison: original Hermes vs Team A's decoupled memory architecture

> Commit hashes here are as recorded during the run; see `commit-hash-mapping.md` for the published ones.

Synthetic, benchmark-**inspired** workloads (MemoryAgentBench-, LongMemEval- and MemoryArena-style). These are not the official datasets and
the numbers are not official scores.

## 1. Answers

| # | Question | Answer on these workloads |
|---|---|---|
| 1 | Does Team A improve memory-dependent accuracy? | **Yes.** 180/234 vs 137/234 (76.9% vs 58.5%, +18.4 points; 95% cluster bootstrap +8.7 to +26.7). Exact sign-flip over 16 clusters p = 0.097, so the conservative test does not reach 0.05 overall. On the static histories all 6 favour Team A (p = 0.031). |
| 2 | Does it reduce absolute tokens? | **Not meaningfully.** 54.65M vs 55.95M total (-2.3%); per objective -5,573 tokens, interval -21,509 to +12,556. Ingestion is 15.2% *more* expensive. |
| 3 | Does it reduce tokens per success? | **Yes.** 303,616 vs 408,425 (-25.7%; cluster interval of the difference excludes zero, p = 0.005). Mostly because more objectives succeed. |
| 4 | Does it improve continual agentic workflows? | **Somewhat, not established.** 64/72 vs 58/72 objectives, first attempt 56 vs 50, fully completed workflow runs 7/12 vs 3/12. Only 4 workflows; the accuracy interval (-2.8 to +20.8 points) includes zero. |
| 5 | Does it reduce RAM? | **No.** With one profile per agent Team A uses 23-39% more (about 73 MB of daemon per profile). With agents sharing one profile it is within 2% of the original. |
| 6 | Does it scale reliably across concurrent agents? | **Yes, as far as tested.** 20 of 20 agents completed correctly in both arms and both topologies, after a serial credential warm-up. One question, one measurement per configuration, nothing above 20. |
| 7 | What remains weaker than, or no better than, original Hermes? | Test-time learning (8/18 each; see 6.2), one workflow (MA-W1 12/18 vs 13/18), more ingestion tokens, more RAM per agent, slower background review. Exhaustive aggregation fails in both (1/18 vs 0/18). |

## 2. What was compared

* **A** - original Hermes at `f42f579cf8bac4918ac9599bece71618afadd846`.
* **B** - Team A final, commit `924a7b199c` (tag `team-a-final-decoupled`; rollback `team-a-frozen-a59ebfd243`), `MA_DECOUPLED=1`.
* Both: real `hermes chat -q` processes, `gpt-6-luna` through `openai-codex`, same budgets, tools, prompts and scorers.
* Harness: commit `10ca400d2b` (tag `final-benchmark-frozen`), fixtures and checksums in `benchmarks/memory_architecture/MANIFEST_FINAL.json` and
  `fixtures_final/`. `final_guard.py` refuses to run unless the decoupled, tiered, single-tool, lean-review configuration is really active and
  product code equals the tag (`results/final-preflight.json`). No product change was made during or after the scored runs.
* 78 objectives per arm and repetition, 3 repetitions: **468 scored executions**.

**Freshness.** The six static histories (S1-S6) use new seeds and were generated for this run, but their question designs are the ones used
during development. The A2 and arena tasks are development task designs with re-seeded data (`MA_FIXTURE_SALT=7000`). Treat this as a
re-seeded evaluation, not a fully held-out one.

## 3. Headline results

| Metric | Original Hermes | Final Team A | Difference |
|---|---:|---:|---:|
| Correct objectives | 137/234 | 180/234 | +43 |
| Overall accuracy | 58.5% | 76.9% | +18.4 points |
| First-attempt accuracy | 55.1% | 73.5% | +18.4 points |
| Total ingestion tokens | 15,751,008 | 18,149,784 | +15.2% |
| Memory-review tokens (all phases) | 0 | 1,446,651 | |
| Learning tokens (all phases) | 0 | 1,027,519 | |
| Evaluation tokens | 40,203,155 | 36,501,057 | -9.2% |
| Total tokens | 55,954,163 | 54,650,841 | -2.3% |
| Cached / uncached input | 42,797,056 / 12,722,636 | 39,604,352 / 14,161,158 | |
| Output tokens | 434,471 | 885,331 | |
| Tokens per success | 408,425 | 303,616 | -25.7% |
| Successes per million tokens | 2.45 | 3.29 | +0.85 |
| Incorrect abstentions | 38 | 14 | -24 |
| Correct abstentions | 13 | 17 | +4 |
| Gold evidence reaching the model (static, mean recall) | 0.627 | 0.907 | +0.280 |
| Complete evidence retrieval (static) | 50.4% | 82.2% | +31.8 points |
| Gold facts in the structured memory store | 10/372 | 142/372 | |
| Memory-tool calls / historical-search calls | 0 / 500 | 536 / 0 | |
| Peak RAM during runs, median MB (see section 7) | 284 | 354 to 426 | +70 to +142 |
| Successful concurrent agents (largest tested) | 20 of 20 | 20 of 20 | 0 |

Uncached input and output tokens are both *higher* for Team A even though the total is slightly lower. If cached input is billed at a
discount, Team A may cost more in money, not less. No pricing was applied here.

## 4. By suite and competency

| Suite | Original | Team A | Original tokens/success | Team A tokens/success |
|---|---:|---:|---:|---:|
| A MemoryAgentBench-inspired | 33/72 | 45/72 | 587,390 | 422,169 |
| B LongMemEval-inspired | 46/90 | 71/90 | 417,974 | 272,391 |
| C MemoryArena-inspired | 58/72 | 64/72 | 295,554 | 251,738 |

| Competency | Original | Team A |
|---|---:|---:|
| A1 accurate retrieval | 12/18 | 18/18 |
| A2 test-time learning | 8/18 | 8/18 |
| A3 long-range understanding / exhaustive aggregation | 0/18 | 1/18 |
| A4 conflict resolution | 13/18 | 18/18 |
| B1 information extraction | 15/18 | 18/18 |
| B2 multi-session reasoning | 4/18 | 9/18 |
| B3 temporal reasoning | 6/18 | 10/18 |
| B4 knowledge updates | 8/18 | 17/18 |
| B5 abstention | 13/18 | 17/18 |
| C continual agentic workflows | 58/72 | 64/72 |

| Static histories | Original | Team A |
|---|---:|---:|
| small / medium / large | 25 / 22 / 24 of 48 | 36 / 34 / 38 of 48 |
| evidence early | 28/90 | 56/90 |
| evidence mid | 19/24 | 23/24 |
| evidence late | 12/18 | 17/18 |

| Repetition | Original | Team A |
|---|---:|---:|
| 1 | 45/78 | 63/78 |
| 2 | 51/78 | 58/78 |
| 3 | 41/78 | 59/78 |

| Workflow (18 objective runs each) | Original ok / first attempt / full | Team A ok / first attempt / full |
|---|---|---|
| MA-W1 | 13 / 10 / 0 of 3 | 12 / 11 / 0 of 3 |
| MA-W2 | 13 / 12 / 0 of 3 | 18 / 15 / 3 of 3 |
| MA-W3 | 18 / 17 / 3 of 3 | 18 / 18 / 3 of 3 |
| MA-W4 | 14 / 11 / 0 of 3 | 16 / 12 / 1 of 3 |

## 5. Team A memory behaviour (18 ingested histories)

* Semantic records: 12 standing (1,723 characters) and 3,848 retrievable (246,064 characters). User records: 5 standing. Episodic: 2,071.
* Startup snapshot: mean 296, median 282, maximum 377 tokens; the single `memd_memory` tool was kept in 18/18 histories.
* Capacity-overflow proposals parked: 0. Pending proposals: 0. Duplicates: 0. Degraded-memory events: 0.
* Requests with prefetched memory: 1,019. Requests with learned procedures: 165.
* Because almost everything is retrievable, the gain comes from prefetch and recall, not from the standing list.
* Prefetch tokens and explicit-retrieval tokens are inside main-agent input and were not measured separately.

## 6. Failure analysis

Every failed execution is listed with its scorer detail in `results/final-analysis/final-analysis.md`.

### 6.1 Retrieval and reasoning
* **Exhaustive aggregation (A3)** - answers return some but not all items or wrong counts. Neither prefetch nor history search enumerates a set.
* **Multi-session (B2) and temporal (B3)** - Team A's remaining failures are partial answers and `UNKNOWN`. Better than original, still weak.
* **Original Hermes** mostly fails by answering `UNKNOWN` (38 incorrect abstentions), especially when the evidence is early in the history.
* Two original-Hermes answers (S5-B5 rep 1, S1-B4 rep 3) were marked invalid for reading profile files instead of using memory tools.

### 6.2 Test-time learning (A2)
The equal score does not mean equal behaviour, and the suite has design limits:
* A2-1 failed in both arms in all repetitions (25 of 90 items stored, one oversize request); A2-2's project convention was mostly missed by both.
* **A2-5 (learn from an earlier failure): Team A 0/3, original 2/3.** The evaluation script executes a compressed, opaque payload. In all
  Team A runs, and in the original's third run, the agent refused to run it (Hermes blocks attempts to decode it in unattended mode, in both arms).
  The learned step was therefore never exercised. The outcome depends on the model's caution toward opaque scripts; three runs cannot tell
  whether Team A's injected context raises that caution. The result is kept as scored.

### 6.3 Workflows
MA-W1's report objective fails often for both arms (`compared` verifier). MA-W4 failures are days with 1 to 5 items left unassigned.

## 7. RAM and concurrency

One question (S3-B1) on the medium-history profile, N real agent processes, after one serial warm-up request. Peak of the whole process tree
plus memory daemons. Every agent in every configuration exited 0 and answered correctly. One measurement per configuration.

| Agents | Topology | Original RSS / USS MB | Team A RSS / USS MB | RSS difference | Original / Team A wall s |
|---:|---|---:|---:|---:|---:|
| 1 | isolated | 252 / 217 | 350 / 274 | +39% | 18 / 32 |
| 5 | isolated | 1,391 / 1,097 | 1,707 / 1,362 | +23% | 35 / 50 |
| 10 | isolated | 2,712 / 2,179 | 3,433 / 2,728 | +27% | 66 / 74 |
| 20 | isolated | 5,389 / 4,352 | 6,717 / 5,419 | +25% | 102 / 131 |
| 5 | shared profile | 1,366 / 1,090 | 1,391 / 1,148 | +2% | 35 / 56 |
| 10 | shared profile | 2,780 / 2,179 | 2,733 / 2,245 | -2% | 52 / 70 |
| 20 | shared profile | 5,411 / 4,323 | 5,440 / 4,415 | +1% | 92 / 115 |

* Isolated: every agent has its own profile, and Team A starts one daemon per profile (about 73 MB RSS each). Shared: all agents use one
  profile, so Team A runs one daemon and total RAM is about the same as the original.
* Steady (median over the run, RSS) at 20 agents: isolated 2,724 vs 2,946 MB, shared 2,670 vs 2,599 MB.
* Databases for 20 isolated profiles: 21 MB (original) vs 108 MB (Team A).
* On this one question Team A used about twice the tokens of the original (75k vs 34k for a single agent). It is one question and should not
  be generalised; section 3 has the suite-wide figures.
* **Correction.** The first pass (`results/final-ram.json`) counted Team A's daemon twice, once in the agent's process tree and once as the
  daemon. Its Team A rows are wrong and kept only as a record. The Team A rows above come from `results/final-ram-b-dedup.json`, measured after
  the sampler was fixed; the original-Hermes rows have no daemon and come from the first pass.
* **The same flaw affects the RAM recorded during the scored runs.** There, Team A's median peak is 354 MB for the agent process tree (which
  normally contains its daemon) and 426 MB if the daemon is added again; maxima 725 and 795 MB. Original: median 284 MB, maximum 696 MB.
  Read Team A's true median as between 354 and 426 MB.

**Background review latency** (from raw logs, under benchmark concurrency): LLM reconciliation median 13.9 s, p95 70.4 s (398 calls);
procedural learning median 4.8 s, p95 17.8 s. Main-agent calls: median 3.8 s (original) and 3.9 s (Team A).

**Retrieval latency** was not re-measured here. From the reliability validation of the same commit
(`decoupled-memory-storage-architecture.md`): p50 297 ms at 10,000 records and 1,377 ms at 50,000, recall@5 1.0. It grows with record count.

## 8. Token accounting

All tokens come from an HTTP-level tap that records every request of every process, identically for both arms.

| | Original Hermes | Final Team A |
|---|---:|---:|
| Raw per-call total | 55,947,625 | 54,646,052 |
| Scored rows total | 55,954,163 | 54,650,841 |
| Difference (raw - rows) | -6,538 | -4,789 |
| Spent but unscored (interrupted ingestions, one requeued workflow) | 1,184,420 | 3,724,742 |

* The rows exceed the raw log by about 0.01%, from the arena workflows. The cause was not found; it is too small to affect any conclusion.
* The unscored tokens come from the rep-1 interruption by the provider usage limit (HTTP 429). Adding them gives 57.14M (A) and 58.38M (B),
  which turns Team A's -2.3% into +2.2%. This is one more reason not to claim absolute token savings.
* Ingestion (15.75M vs 18.15M) splits into main agent 15.59M / 16.36M, memory review 0 / 1.33M, procedural learning 0 / 0.30M and other
  0.16M / 0.16M. Ingestion cost is counted once per history.

## 9. Statistics

Executions are not independent: eight questions share a history, three repetitions share everything, workflow objectives depend on each
other. Intervals are bootstraps over 16 clusters (6 histories, 6 A2 tasks, 4 workflows); the sign-flip test is exact over clusters.

| Scope | clusters | accuracy difference, points [95%] | p | tokens per success difference [95%] |
|---|---:|---|---:|---|
| all | 16 | +18.4 [+8.7, +26.7] | 0.097 | -104,462 [-190,418, -40,612] |
| static histories | 6 | +25.7 [+15.3, +34.7] | 0.031 | -162,948 [-287,550, -70,747] |
| A2 | 6 | +0.0 [-27.8, +22.2] | 1.000 | +25,734 [-1.16M, +1.29M] |
| arena | 4 | +8.3 [-2.8, +20.8] | 0.500 | -43,816 [-89,264, +14,454] |

With this few clusters the percentile intervals are optimistic.

## 10. Deviations and limitations

* The provider usage limit interrupted rep 1. Completed rows were kept, interrupted ingestions restarted, and one Team A workflow (MA-W4)
  with a zero-token infrastructure objective was rerun from the start.
* Rows classed as infrastructure failures: 1 (A) and 4 (B), including restart `runner_error` rows caused by orphan processes. None is scored.
* `final_driver.py` (restarts and resumes the frozen runner) and `final_analysis.py` were written after the freeze. They do not change how a
  run executes or is scored. `ram_scale.py` was also extended after the freeze.
* Expired-token warnings (401) appear at process start in every run; no scored row carries an authentication failure.
* Known limitations carried forward, not fixed: weak exhaustive aggregation and multi-session recall; standing classification uses text cues,
  so bare imperatives may not enter standing; the selective reviewer may miss third-person statements; the total-cap refusal can report the
  wrong capacity; one pre-existing memory test fails; concurrent OAuth refresh needs a serial warm-up.
* One model, one provider, one machine (Windows 11).

## 11. Artifacts and reproduction

Under `benchmarks/memory_architecture/`: `results/final-{static,a2,arena}-r{1,2,3}/` (rows, per-call usage logs, traces, agent logs),
`results/final-analysis/` (`final-analysis.md`, `units.csv`, `summary.png`), `results/final-ram.json` and `final-ram-b-dedup.json`, `MANIFEST_FINAL.json`,
`fixtures_final/`, `validation/validation-final.json`.

Earlier results (`rep1-*`, `rep2-*`, and the fix and diagnosis stages) are kept unchanged. They measure earlier checkpoints and are not
mixed into this comparison.

```powershell
git checkout final-benchmark-frozen
```
```powershell
python -m benchmarks.memory_architecture.validate_static --final
```
```powershell
python -m benchmarks.memory_architecture.final_driver
```
```powershell
python -m benchmarks.memory_architecture.final_analysis
```

RAM test (needs ingested S3 profiles under `%TEMP%\ma_runs\ram_base\final-A` and `final-B`; set `RAM_QUESTION=S3-B1` and `MA_DECOUPLED=1`):
```powershell
python -m benchmarks.memory_architecture.ram_scale --arms final-A final-B --ns 1 5 10 20 --warm --out final-ram
```

The driver and analysis scripts come from the commit that adds this report, so copy them onto the frozen tag or run from that commit.
