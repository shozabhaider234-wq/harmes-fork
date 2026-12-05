# Remaining experiments, 4 December 2026

Code: `memd/single-memd-tool` at `3d17b7a023`, Rust daemon release build. Machine: 12 logical CPUs, 15.7 GB RAM,
Windows 11. Model tests: `openai/gpt-6-luna` through Nous, synthetic facts, throwaway profiles (all deleted).
Each model case ran twice. Some model tests ran at the same time as each other, so wall-clock times are rough.

Setups: **Original** (built-in memory), **Two** (memd, `memory` + `memd_memory`, the default), **One**
(memd, startup list, only `memd_memory`).

## 1. Memory scalability (100 / 1,000 / 10,000 records)

No model calls. Records differ mostly by a project number, which is a hard case for ranking. Records went in through
the daemon's direct `store` call.

| | 100 | 1,000 | 10,000 |
|---|---|---|---|
| Store, median | 11 ms | 12 ms | 12 ms |
| Search, 20 results, median / p95 | 9 / 12 ms | 13 / 16 ms | 69 / 80 ms |
| Right record first (of 100 queries) | 97 | 96 | 83 |
| Right record in the 20 | 100 | 100 | 100 |
| **Search, 10 results, median** | **38 ms** | **617 ms** (30 queries) | **28,900 ms** (2 queries) |
| Daemon working set | 136 MB | 138 MB | 141 MB |
| Database on disk | 5.6 MB | 6.9 MB | 33 MB |
| Full inventory call | works | works | **fails** (response over 1 MiB) |
| Startup list | 17 of 100 listed | 17 of 1,000 listed | 17 listed, built from search |

### Finding: search with 11 or fewer results was far slower (fixed)

On a 1,000-record copy, keyword and hybrid search took about 565-630 ms for 1, 5, 8, 10 or 11 results and 3-11 ms for
12 or more. Vector-only search took 9-11 ms at every size, so the keyword query is the slow part. In a Python SQLite
reproduction (3.50.4), writing the join as `CROSS JOIN` took a 10-result query from 41 ms to 2 ms with the same rows.
The cause and the fix in the daemon follow.

Before the fix, the plugin's default of 10 results (`top_k`), twice per `recall`, with a 5-second client timeout,
meant `recall` failed at 10,000 records.

**Cause, confirmed in the bundled SQLite 3.48.0:** with the engine's bound parameters and a `LIMIT` of 11 or less,
the planner started from the scope index and re-ran the full-text match once per stored record; from 12 up it started
from the full-text match. (The Python reproduction above used literal values, which hid the difference in the plan.)

**Fix, 5 December (commit `a118f393b6`):** `CROSS JOIN` in `SqliteStore::retrieve_with_options` pins the full-text match as
the outer loop. New Rust test: on 1,500 records a 5-result search took 1.15 s against 5 ms for 50 results before.

| Search, 10 results, median (100 queries) | 100 | 1,000 | 10,000 |
|---|---|---|---|
| Before (first run) | 38 ms | 617 ms | 28,900 ms (2 queries) |
| After (`local_measure.py scale` rerun) | 5.6 ms | 18 ms | 116 ms |
| Right record first / in the 10, after | 97 / 100 | 92 / 100 | 77 / 100 |

Old against new daemon on one 10,000-record database (`recall_scale.py`):

| | Before | After |
|---|---|---|
| Search, 10 results, median (5 queries) | 43.3 s | 41 ms |
| Plugin `recall`, end to end (5 queries) | all 5 timed out at 5 s | 70-90 ms, 10 hits each |
| Search, 20 results, median (20 queries) | 40 ms | 42 ms |
| Search in a 2-record namespace inside that store | 17 ms | 22 ms |

Results and their order were identical. The 20-result and store times in the full rerun were slower than in the first
run (10,000 records: 117 ms against 69 ms); the same-database comparison shows no such change from the fix, so this is
probably machine load, not verified. Asking for 10 results ranks the right record first less often than asking for 20
(77 against 83 of 100 at 10,000); that comes from fusing two shorter lists and is unchanged by this fix.

### Other limits at scale

- The startup list holds only about 17 of these facts, so above that size it is partial and one-tool mode does not apply.
- At 10,000 records the inventory call that the native memory store uses did not fit in one response (next finding).

### Finding: saves failed in large namespaces (fixed)

Hermes caps its own memory at 2,200 characters by default, so this needs `memory_char_limit` raised far above that
(here 5,000,000). A real agent with a scripted model then called the `memory` tool once (`save_large.py`):

| Records already stored | 100 | 500 | 1,000 | 2,000 | 10,000 |
|---|---|---|---|---|---|
| Stored records as JSON | 0.07 MB | 0.34 MB | 0.69 MB | 1.4 MB | 6.9 MB |
| Save, before | works | works | **fails** | **fails** | **fails** |
| Memory loaded at agent start, before | yes | yes | yes | **no** | **no** |
| Save, after | works | works | works | works | works |

**Cause:** every save sent the whole inventory back twice (what was read and what was wanted) in one request capped
at 1 MiB, and reading it was capped at 1 MiB too.

**Fix:** a new daemon operation, `native_edit`, receives only the operations and applies them in one SQLite
transaction; `inventory` is read in pages. The daemon and the plugin have to be updated together.

| Single edit in the daemon, median of 30 | 100 | 1,000 | 10,000 |
|---|---|---|---|
| Add | 7 ms | 16 ms | 27 ms |
| Replace | 7 ms | 16 ms | 27 ms |
| Remove | 3 ms | 7 ms | 25 ms |
| Full listing, all pages (one run) | 3 ms | 49 ms | 824 ms |

Edit time still grows with the store, because the daemon scans the namespace's entries to match text and count the
limit. Reading everything still happens at agent start, in dry runs and to word a refused edit. Moving and reclaiming
records between stores (`profile_storage.py`, `profile_reclaim.py`) still use compare-and-swap (next finding).

### Finding: large namespaces could not be moved or reclaimed (fixed, 5 December)

Both send the whole inventory twice in one request. A `compare_exchange` over 1 MiB is now sent in parts that the
daemon joins, so it stays one transaction. A test moves and reclaims 1,500 records with a supersession link across
them. Moving 2,000 records with real embeddings took 50 s (measured as one exchange; it delays that session start
once). Removing them took 1.4 s.

The daemon now lists its capabilities in `ping`, and the plugin refuses an older daemon at setup with
`incompatible_daemon` and what to do.

### Reading a 10,000-record namespace (`startup_reads.py`)

| | Time before | After | Peak memory added before | After |
|---|---|---|---|---|
| Check for new facts, on every message | 841 ms | **1.1 ms** | 16.5 MB | 0.1 MB |
| Record move at session start (nothing to move) | 898 ms | 826 ms | 21.7 MB | 8.0 MB |
| Memory store load at start | 2,145 ms | 2,255 ms | 18.7 MB | 8.1 MB |
| Startup list | 1,016 ms | 1,012 ms | 21.1 MB | 12.8 MB |

The per-message check now asks only for records updated since the snapshot, through a new index. The other reads
still go through the whole namespace once each, but keep only what they need from each page. The load time of the
memory store is mostly Hermes' own processing of the entries, not the daemon.

### Ranking (`rank_eval.py`, local searches, no model)

Each branch of hybrid search offered only as many candidates as results asked for, so a record ranked first by one
branch lost to records both branches ranked anywhere. Now each branch offers at least 100 and the rank constant is 10
(was 60). Variants were compared on one set of questions and reported on another. Doubling the keyword weight ranked
identifiers perfectly but worsened reworded questions, so it was not used.

| Right record first, 10 results (test questions) | 1,000 before | after | 10,000 before | after |
|---|---|---|---|---|
| Lookup by identifier (100) | 91 | 99 | 77 | 96 |
| Direct question about an ordinary fact (3) | 3 | 3 | 3 | 3 |
| Reworded question (9), first / in top 3 | 7 / 8 | 7 / 9 | 7 / 8 | 7 / 9 |
| Median search time, identifiers | 29 ms | 31 ms | 190 ms | 191 ms |

The reworded sets are small, so they show no harm rather than a gain. Absolute hybrid scores are now larger; a
configured `minimum_utility_per_token` is unaffected because context selection converts scores to ranks.

## 2. RPC and end-to-end latency

| Call | Median |
|---|---|
| Ping on an open connection | 0.1-0.3 ms |
| New connection plus ping | 0.2-1.1 ms |
| Store | 12 ms |
| Search, 20 results, 1,000 records | 13 ms |
| Daemon cold start (empty) / restart | 450 ms / 380-430 ms |

Whole one-question run, including starting Hermes (held-out test, median): Original 17.8 s, Two 19.8 s, One 20.4 s.

## 3. Shared daemon RAM with 1, 5, 10, 20 agents (daemon only)

1,000 records, 15 s of continuous searching. Each "agent" is a bare client process (about 28 MB), **not** a full
Hermes process, so this measures the daemon only. Full Hermes agents are compared in section 3b.

| Agents on one daemon | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Daemon peak working set | 136 MB | 138 MB | 138 MB | 139 MB |
| Search p50, 20 results | 11 ms | 30 ms | 60 ms | 123 ms |
| Searches per second, all agents | 91 | 166 | 166 | 163 |

Five separate daemons used 669 MB against 138 MB for one shared daemon with five clients. Throughput stops rising
after about 5 agents, and latency then grows with the queue. With 10 results (the plugin default) one agent saw
411 ms and 10 agents saw 4.1 s.

## 3b. Total RAM of full Hermes agents (5 December 2026)

Each agent is a real `HermesCLI` process with default tools, kept alive after four turns that include a real memory
save and a real search. The model is a local server with scripted replies (no tokens). **Original** is the genuine
upstream checkout `f42f579cf8`, the commit this fork started from. 3 repeats, medians. Figures are the whole total:
all agent processes plus any `memd.exe`.

Private committed memory, MB:

| Agents | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Original Hermes | 164 | 814 | 1,630 | 3,261 |
| Fork, built-in memory | 164 | 815 | 1,628 | 3,253 |
| Fork, one shared daemon | 280 | 928 | 1,736 | 3,356 |
| Fork, one daemon per agent | 279 | 1,394 | 2,794 | not run |
| **Shared daemon against Original** | +116 (+71%) | +114 (+14%) | +106 (+7%) | +94 (+3%) |
| Shared daemon against separate daemons | +1 | -466 (-33%) | -1,058 (-38%) | - |

Working set, MB:

| Agents | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Original Hermes | 188 | 935 | 1,871 | 3,739 |
| Fork, built-in memory | 189 | 936 | 1,869 | 3,737 |
| Fork, one shared daemon | 322 | 1,068 | 1,997 | 3,851 |
| Fork, one daemon per agent | 321 | 1,608 | 3,205 | not run |

- Sharing the daemon does **not** make the fork use less RAM than original Hermes. It used more at every size.
- The daemon is about 116 MB committed (135 MB working set). A Hermes agent is about 163 MB, and memd barely changes
  that: at 20 agents the shared-daemon agent processes totalled 22 MB less than Original's, far less than the daemon.
- Sharing does save a lot compared with giving every agent its own daemon.
- Peak during the turns was within 4 MB of the figure after them.

### Finding: concurrent saves can fail with a shared daemon

All agents were told to save at the same moment. With one shared daemon, 4 of 108 saves failed with "Memory changed
concurrently; retry against the current inventory" (1 of 5, 1 of 10 and 2 of 20 agents, in three runs). Original and
the fork's built-in memory, with all agents writing one file, had no failures in 108 saves each; separate daemons had
none in 48. `RustMemoryStore._mutate` (`memd/clients/python/native_store.py`) tries the compare-and-swap once and
does not retry, and its lock covers only one process; built-in memory holds a file lock across the read and write.
The error reaches the model; whether a real model retries was not tested.

**Fixed on 5 December (commit `a1b917a3b6`):** a save that loses the race now re-reads the inventory,
redoes the edit and retries for up to 10 s with a short random pause.

| 20 processes, 5 saves each, one daemon (`save_stress.py`) | Before | After |
|---|---|---|
| Saves succeeded and stored | 5 of 100 | 100 of 100 |
| Save time, median / slowest | 0.12 / 0.32 s | 0.24 / 3.8 s |

With `native_edit` (above) the retry is gone, because the daemon applies edits one after another. The same test then
saved 100 of 100 (median 0.09 s, slowest 0.17 s), and 100 of 100 into a namespace already holding 10,000 records
(median 0.59 s, slowest 0.83 s).

The "before" times are mostly quick failures. Rerunning the shared-daemon full-agent runs with the fix: 108 of 108
saves succeeded, and committed memory after the turns was 278 / 925 / 1,736 / 3,356 MB at 1 / 5 / 10 / 20 agents
(unchanged within 3 MB; the table above is from the first run). Load heavier than this could still exceed 10 s and
return the same error.

### Limits

Scripted model, not a real one; four short turns; a store of about six records; one machine; separate daemons capped
at 10 agents for free memory; shared means agents of one profile. In the search turn the built-in setups ran
`session_search` and the memd setups `memd_memory` recall. Raw rows: `results/ram-agents-101649.jsonl`.

## 3c. Where the memory goes (`ram_profile.py`, 5 December)

**Daemon, private committed:** 1.4 MB at start with synthetic embeddings and 5 MB after 1,000 records and 100
searches. With the real model it is 112 MB right after start (peak working set 251 MB while loading), 120 MB after
1,000 records and searches, and 134 MB after one 512-token record. So about 107 MB is the embedding model and its
runtime: the model file alone is 86 MB of 32-bit weights, and two single allocations of 45 and 16 MB appear on load.
Making the daemon much smaller means a smaller or quantized model, which changes embeddings and needs stored records
re-embedded. That was not tried.

**One agent, private committed, MB (upstream / fork built-in / fork with memd):**

| After | Upstream | Built-in | memd |
|---|---|---|---|
| Interpreter | 18 | 17 | 18 |
| Importing `cli` | 62 | 63 | 62 |
| `HermesCLI()` | 76 | 76 | 76 |
| Agent initialised | 142 | 142 | 143 |
| Four turns | 162 | 162 | 162 |

About 124-128 MB of the 162 MB is imported Python modules (2,619 of them): `hermes_cli` 14-22, `openai` 9-12,
`model_tools` 9, `tools` 6-8, `agent` 4-12, `rich` 5-10, `prompt_toolkit` 6-10, `snowballstemmer` 4-8 (it loads every
language for one English stemmer). The split between packages shifts with import order. A forced garbage collection
freed nothing. Original Hermes is the same, so this overhead is not from the fork or memd.

## 3d. Redundant retrieval: a wording change that was not kept (5 December)

In the held-out run, one-tool mode searched on 9 of 10 reworded questions although its queries often held the answer.
The tool's `action` description called any question about a "fact" a recall request, so a tighter wording was tried.
Real model, one-tool mode, 18 new questions, 2 runs each (`recall_wording.py`):

| 36 runs each | Earlier wording | Tried wording |
|---|---|---|
| Correct | 36 | 36 |
| Reworded questions that searched (of 18) | 11 | 8 |
| Tokens, reworded questions | 117,494 | 105,468 (-10%) |
| Tool calls, past events (8 runs) | 14 | 17 |
| Tokens, past events | 97,828 | 117,078 (+20%) |
| Direct questions that searched (of 6) | 0 | 0 |
| **Total tokens** | **286,397** | **299,086 (+4%)** |

The saving on reworded questions was offset elsewhere, and the samples are too small to separate either change from
chance. The earlier wording stays. Wording alone is unlikely to settle this: the model still searched on 8 of 18
reworded questions with the tried wording.

## 4. Subagent memory access

`delegation.memd.enabled` is off by default. "Original" subagents have no memory by design.

| Case (correct of 2) | Original | Two, access off | Two, access on | One, access on |
|---|---|---|---|---|
| Subagent answers a saved fact | 0 | 0 | 2 | 2 |
| Subagent answers a past event | 0 | 0 | 2 | 2 |
| Save by subagent leaves memory unchanged | 2 | 2 | 2 (refused: read-only) | 2 (refused: read-only) |
| Another profile's fact stays hidden | 2 | 2 | 2 | 2 |

Follow-up with the one-shot child limit raised to 3 (correct of 2):

| | Two off | Two on | One off | One on |
|---|---|---|---|---|
| One saved fact | 0 | 2 | 0 | 2 |
| Three parallel subagents | 0 | 2 | 0 | 2 |
| Tokens, three-subagent turn | 85,516 | 33,698 | 74,680 | 21,173 |

- With the startup list on, a subagent with access answered listed facts without calling memory.
- The first run's three-subagent case is excluded: `delegation.oneshot_max_children` is 2 by default.

## 5. Long conversation and compression

13 messages (about 8 large log blocks, a chat-only fact, a correction), compression forced with
`compression.threshold_tokens: 14000`, then 6 questions. 2 runs.

| | Original | Two | One |
|---|---|---|---|
| Correct after compression | 12/12 | 12/12 | 12/12 |
| Messages compacted per run | 28 | 63 | 34-36 |
| Model calls | 42 | 58 | 49 |
| Tool calls | 8 | 33 | 19 |
| Total tokens | 476,530 | 768,206 (+61%) | 532,832 (+12%) |
| New input + output | 111,343 | 124,784 | 123,934 |
| Tokens in the 6-question phase | 177,212 | 422,560 | 183,956 |

- memd also saved chat facts that nobody asked it to remember. In Two, both runs ended with a saved entry that still
  carried the old release date alongside the corrected one. Original saved only what was asked.
- Token totals come from session records and may not include the summarizer's own calls.

## 6. Learning enabled against disabled (Prime)

Six training turns showing a house format (4 labeled success, 2 failure), then the real `/memd-learn review`, then
6 held-out requests that never mention the format, twice. Both profiles use memd with two tools.

| | Off | On |
|---|---|---|
| Held-out requests in the house format | 0/12 | 12/12 |
| Unrelated questions correct | 4/4 | 4/4 |
| Tokens per held-out turn | 4,408 | 4,534 (+126) |
| New input + output per held-out turn | 33 | 435 |

The review accepted one rule (validation: 0/2 without it, 2/2 with it). This shows the pipeline works for one simple
formatting rule. It says nothing about harder procedures, and the review's own token cost was not measured.
The first run is excluded: a test file of mine named `compression.py` shadowed a standard library module and the
review crashed.

## 7. Held-out benchmark

14 facts, 2 user preferences and 4 events never used while tuning; 24 questions, 2 runs, fresh profile per question.
Original has no event records, so the events sat in its notes.

| | Original | Two | One |
|---|---|---|---|
| Correct of 48 | 48 * | 48 | 48 |
| Model calls | 86 | 79 | 95 |
| Tool calls | 38 | 31 | 47 |
| Total tokens | 414,902 | 412,017 | 415,780 |
| New input + output | 23,018 | 26,400 | 31,291 |
| Tokens, direct fact question | 4,812 | 4,806 | 3,844 (-20%) |
| Tokens, reworded question | 5,376 | 5,858 | 7,705 |
| Tokens, past event | 12,404 | 12,643 | 15,378 |
| Tokens, unanswerable | 19,962 | 18,306 | 16,368 |

\* Scored 47 by the script; the one "miss" was a correct "it doesn't specify" with a curly apostrophe.

- Every setup is at the ceiling, so this benchmark cannot separate them on accuracy.
- Total tokens are even. One uses 36% more new tokens than Original.
- One called `recall` on 9 of 10 reworded questions although the fact was in its list; its queries often already
  contained the answer. This is the main avoidable cost seen here.

## What can and cannot be claimed

Supported by these tests:
- One shared daemon serves 20 clients in about 139 MB.
- 20 processes saving to one daemon at once lost no saves (100 of 100), also with 10,000 records already stored.
- With `memory_char_limit` raised, a real agent saves into a 10,000-record namespace (scripted model).
- With full agents, one shared daemon uses 33-38% less total RAM than one daemon per agent (5 and 10 agents).
- Subagent memory is opt-in, read-only, and stays within the profile.
- Learned guidance can be turned into behaviour on new requests for a simple rule.
- After compression, and on 24 new questions, memd was as accurate as original Hermes.

Not supported:
- "memd uses fewer tokens than original Hermes": totals were even on the held-out set and higher after compression.
- "memd is more accurate": no difference was measurable.
- "The shared daemon uses less RAM than original Hermes": it used 94-116 MB more at 1 to 20 agents.
- "memd costs nothing at 10,000 records": saves, search, moves and reclaim work, but startup still reads everything.

Not tested: other models, the interactive screen, large stores with a real model.

## Reproducing

Scripts are in this folder: `local_measure.py` (sections 1-3, no model calls), `ram_agents.py run 3 1,5,10,20`
(section 3b, no tokens), `save_stress.py 20 5` (add `10000` for the large store), `save_large.py after`, `recall_scale.py` (after `local_measure.py scale`), `subagents.py`,
`subagents_followup.py`, `long_chat.py`, `learning.py run`, `heldout.py`, with shared helpers in `harness.py`.
Local results: `results/`. Raw model rows: `E:\AI_Project_Sem3\bench-tmp\remaining\`.
The model tests used about 5.1 million tokens, mostly cached, including the excluded learning run.
