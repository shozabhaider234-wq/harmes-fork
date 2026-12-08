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

## 8. Quantized embedding models (`retrieval_eval.py`, 5 December)

The installed model is `Qdrant/all-MiniLM-L6-v2-onnx` (32-bit, matched by checksum). Three published variants were
downloaded with permission into `E:\AI_Project_Sem3\bench-tmp\quant-models` and checked against their published
checksums; nothing was installed. 1,000 synthetic distractors plus 26 facts and 8 events.

| Model | File | Daemon committed after load | Peak working set | Store, median |
|---|---|---|---|---|
| 32-bit (installed) | 86 MB | 112 MB | 251 MB | 46 ms |
| 16-bit (`Xenova`, `model_fp16`) | 43 MB | 72 MB, 209 MB after use | 142 MB | 68 ms |
| int8 (`Xenova`, `model_int8`) | 22 MB | **49 MB**, 57 MB after use | 92 MB | 30 ms |
| uint8 (`sentence-transformers`, `quint8_avx2`) | 22 MB | 50 MB, 58 MB after use | 93 MB | 44 ms |

Hybrid search, right memory first / in the top 10:

| Questions | 32-bit | 16-bit | int8 | uint8 |
|---|---|---|---|---|
| Direct (9) | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 |
| Reworded (14) | 10 / 13 | 10 / 13 | 10 / 13 | 10 / 13 |
| Past events (8) | 5 / 8 | 5 / 8 | 5 / 8 | 5 / 8 |
| Reworded again (34) | 18 / 33 | 18 / 33 | 18 / 31 | 19 / 30 |
| Identifier lookups (100) | 98 / 100 | 98 / 100 | 98 / 100 | 99 / 100 |

Vector search alone on identifiers is weaker when quantized (first of 100: 44, 44, 37, 31). int8 is the useful one:
it more than halves daemon memory and stores faster, and loses 2 of 34 reworded questions from the top 10. Switching
changes the embeddings, so stored records would have to be re-embedded; the engine refuses a different model on an
existing database and has no re-embed command yet. 16-bit is not worth using on this CPU runtime.

## 9. Keyword-only against hybrid and vector search

32-bit model, right memory first, at 1,000 / 10,000 distractors:

| Questions | Keyword only | Vector only | Hybrid |
|---|---|---|---|
| Direct (9) | 9 / 9 | 9 / 9 | 9 / 9 |
| Reworded (14) | 6 / 6 | 11 / 10 | 10 / 10 |
| Past events (8) | 5 / 6 | 5 / 5 | 5 / 5 |
| Reworded again (34) | 13 / 13 | **28 / 28** | 18 / 17 |
| Identifier lookups (100) | 100 / 100 | 44 / 26 | 98 / 95 |
| Median time, direct questions | 4 / 4 ms | 40 / 74 ms | 44 / 191 ms |

Keyword-only would remove the need for the model at query time but finds reworded questions far less often (in the
top 10: 19 against 32 of 34 at 10,000). Hybrid is the only mode good at both, yet is well behind vector-only on the
reworded set. The previous ranking was slightly worse on every row (17 of 34 first), so this is not from the recent
change. Fusion variants computed from the same two branches at 1,000:

| First of | Shipped | Vector x2 | Common words removed from the keyword query | Both |
|---|---|---|---|---|
| Reworded again (34) | 18 | 23 | **24** | 25 |
| Reworded (14) | 10 | 11 | 10 | 11 |
| Identifiers (100) | 98 | 88 | **98** | 88 |

Removing common words looks best here, but on the smaller sets of section 1 it did worse on reworded questions (5-6
against 7 of 9 first). It was not implemented; it needs a larger independent question set first.

## 10. Imports and a first deferred import (`import_profile.py`)

One agent, about 162 MB. Largest third-party packages, with their dependencies: `openai` 18 MB, `rich` 8,
`prompt_toolkit` 8, `snowballstemmer` 7.5, `httpx` 7, `requests` 7, `ruamel` 5, `httpcore` 5, `pydantic` 3.

- **Kept (experimental):** the tool-search catalog stemmed every tool description at startup. It now stems at the
  first search and imports the stemmer then. Agent committed memory, 3 runs each: 164.3 to **159.4 MB** (-4.9 MB),
  39 fewer modules. A session that does search pays it back at that point.
- **Reverted:** deferring `requests` in `agent/models_dev.py` saved nothing, because `tools/browser_camofox.py`
  imports it at startup as well.
- `openai`, `rich`, `prompt_toolkit` and `ruamel` are used by every CLI start.

## 11. Startup list selected in the daemon

The daemon now filters, ranks, de-duplicates and cuts off the facts of the startup list (`snapshot_candidates`).
At 10,000 records, same process, text identical at both budgets:

| Startup list | Listing every record | Selected in the daemon |
|---|---|---|
| Median time (budget 800 / 2,000) | 888 / 661 ms | **132 / 109 ms** |
| Python peak allocation | 8.7 MB | 0.6-1.5 MB |

A test checks the two give the same text and IDs across ineligible kinds of record. The eligibility rules now exist
in both Rust and Python (the Python ones still serve per-message updates). One difference: past the limit (as many
facts as the budget has tokens) a short fact can no longer fill leftover space in a partial list.

## 12. Deterministic prefetch against model-driven retrieval (`prefetch_eval.py`, 5 December)

Experimental and off by default (`"task_prefetch": true` in `memd.json`). For every message the plugin runs one
hybrid search per namespace with the user's words and attaches up to 5 matches within cosine distance 0.72 (at most
300 tokens), once per conversation, past events included. The cut-off was chosen on the earlier question sets: it
kept 51-53 of 56 right memories and attached nothing to ten unrelated questions. The run below uses new facts and
questions: real model, 16 questions, 2 runs, fresh profile per question. One question of one setup failed to run
and is excluded from all four (31 each).

| 31 questions | Model searches (no list) | Prefetch (no list) | Startup list, one tool | List + prefetch |
|---|---|---|---|---|
| Correct | 31 | 31 | 31 | 31 |
| Model calls | 49 | 35 | 72 | 38 |
| Tool calls | 18 | 4 | 41 | 7 |
| Total tokens | 247,021 | 173,537 (-30%) | 313,952 (+27%) | **150,931 (-39%)** |
| New input + output | 16,514 | 11,542 | 26,795 | 10,687 |
| Tokens run 1 / run 2 | 109 / 138 k | 84 / 89 k | 143 / 171 k | 71 / 79 k |

- Past events (8 per setup): searched 7, 0, 8 and 0 times.
- Unanswerable questions (4): every setup still searched; prefetch cannot show that something is absent.
- List + prefetch used 52% fewer tokens than the list alone.
- Attached text is stored with the user message and replayed unchanged, so the cached prefix is not disturbed. It
  does grow the conversation; long conversations were not measured here.
- Small sets, one model, one-question conversations, about a dozen stored facts.

## 13. Repeat of the full-agent RAM measurement (5 December, with the changes above)

Same method as section 3b (3 repeats, medians, scripted model, no tokens), with the rebuilt daemon (32-bit model)
and the deferred stemmer in the fork.

| Private committed, MB, at 1 / 5 / 10 / 20 agents | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Original Hermes | 164 | 816 | 1,630 | 3,265 |
| Fork, built-in memory | 161 | 802 | 1,603 | 3,206 |
| Fork, one shared daemon | 276 | 913 | 1,708 | 3,294 |
| Fork, one daemon per agent | 276 | 1,382 | 2,771 | not run |
| **Shared daemon against Original** | +112 (+68%) | +97 (+12%) | +78 (+5%) | +29 (+0.9%) |
| Same, first measurement | +116 | +114 | +106 | +94 |

Each memd agent is now about 159 MB against 163 MB for Original, so the 116 MB daemon would be paid back at roughly
27 agents (extrapolated, not measured). The daemon is unchanged; the int8 model of section 8 was not used. Every
save was stored and there were no tool errors in 45 runs.

## 14. Repeat of the held-out token benchmark (5 December, with the changes above)

`heldout.py heldout-repeat.jsonl`: the questions of section 7, real model, 48 per setup, with list + prefetch added.

| 48 questions | Original memory | Two tools | One tool + list | List + prefetch |
|---|---|---|---|---|
| Correct | 48 * | 48 | 48 | 48 |
| Model calls | 78 | 78 | 98 | 75 |
| Tool calls | 30 | 30 | 47 | 27 |
| Total tokens | 369,491 | 402,823 | 424,058 | **321,694** |
| New input + output | 23,757 | 33,246 | 35,527 | 27,111 |
| Total tokens, section 7 | 414,902 | 412,017 | 415,780 | not run |
| Tokens per past-event question | 7,682 | 10,210 | 15,749 | **3,971** |
| Past-event questions that searched (of 8) | 2 | 8 | 8 | 0 |
| Tokens per reworded question | 4,900 | 5,834 | 7,640 | 6,465 |
| Reworded questions that searched (of 10) | 1 | 2 | 9 | 6 |

\* Scored 47; the one "miss" was a correct "it doesn't state" with a curly apostrophe.

- List + prefetch used 13% fewer total tokens than the fork's built-in (original-style) memory in this run, 7% and
  18% in its two repeats. The same original-style setup used 11% fewer tokens than in section 7, so differences of
  that size are within what varies between runs. Against one tool + list in the same run it used 24% fewer.
- New (uncached) tokens were still 14% higher than with original-style memory.
- The prefetch cut-off was calibrated partly on these facts; section 12 is the independent set.
- "Original memory" here is this fork with its built-in memory, not the upstream checkout.
- Prefetch does not help reworded questions about facts already listed (it skips them), and every unanswerable
  question still searched.

## 15. Re-embedding command (`hermes memd reembed`)

`--model-dir DIR` previews, `--apply` does it, with the profile's daemon stopped. The daemon holds the current
database under an exclusive lock, builds a complete re-embedded copy beside it, switches `memd/model.json` to the new
database and model (named by the model file's checksum), then retires the old database so nothing can open it and
write where it is no longer read. Nothing is deleted; going back is the same command with the previous model folder.
Before this, swapping the model file would have silently mixed two models' vectors, because the plugin always labeled
the model `model-v1`. Tests: records identical afterwards, a database in use is refused, the retired one does not open.

## 16. Prefetch: cut-off for int8, fewer wrong matches, no repeats after resume

- int8 and 32-bit distances are nearly identical, so the 0.72 cut-off holds for both (`threshold_eval.py`).
- Added `max_gap` 0.2: only matches within that distance of the closest one are attached. With the ranking of
  section 17, on the third question set: right memory attached 12 of 13 with or without it (both models), other
  memories attached per question 1.54 to 0.85, 1 of 30 unrelated requests attached something.
- The record of what had been attached lived only in the process, so every resumed session attached it again. The
  plugin now also skips anything found in the session's live messages in `state.db` (attached, searched or said);
  rewound and compacted messages do not count.

## 17. Query-dependent fusion (`adaptive_eval.py`), adopted

Rule: if the query holds no digit, the vector branch counts four times; otherwise unchanged. Chosen on earlier
question sets, reported on 33 new reworded questions and 100 other identifier lookups. The daemon reproduces these.

| Right memory first / top 3 / top 10 | 1,000 before | after | 10,000 before | after |
|---|---|---|---|---|
| Reworded, new (33) | 17 / 23 / 31 | **21 / 27 / 32** | 16 / 23 / 31 | **21 / 27 / 32** |
| Identifier lookups, new (100) | 100 / 100 / 100 | same | 92 / 100 / 100 | same |
| Reworded, earlier sets (48) | 25 / 35 / 42 | 34 / 41 / 45 | 26 / 37 / 42 | 33 / 40 / 45 |

An identifier without any digit gets the heavier vector weight; that case was not measured separately.

## 18. Cached and uncached tokens (`cache_report.py`)

Input is recorded as uncached and cache-read; this provider reports no cache writes.

| Held-out repeat, 48 questions | Original memory | Two tools | One tool + list | List + prefetch |
|---|---|---|---|---|
| Uncached input | 20,420 | 29,831 | 30,823 | 23,998 |
| Cached input | 345,734 | 369,577 | 388,531 | 294,583 |
| Output | 3,337 | 3,415 | 4,704 | 3,113 |
| Input, if cached costs a tenth (assumed) | 54,993 | 66,789 | 69,676 | 53,456 |

| New-question set, 31 questions | Model searches | Prefetch | Startup list | List + prefetch |
|---|---|---|---|---|
| Uncached input | 13,845 | 10,423 | 23,489 | 9,173 |
| Cached input | 230,507 | 161,995 | 287,157 | 140,244 |
| Input, if cached costs a tenth (assumed) | 36,896 | 26,623 | 52,205 | 23,197 |

92-95% of input was cached in every run. Weighted that way, list + prefetch is about level with original memory on
the held-out set (-3%), and 37% below model-driven search on the new set. Cache hits depend on what the provider
still holds, including identical prefixes from other setups, so uncached figures are noisier than totals.

## 19. Full-agent RAM with the int8 model

Same method as section 3b, 3 repeats, medians. In the int8 setup each home was seeded with the 32-bit model and then
moved with the real `hermes memd reembed --apply`; every one of its agents recalled the seeded fact and saved.
The fork includes the changes up to section 15 (frozen copies of plugin and daemon for the whole run).

| Private committed, MB, at 1 / 5 / 10 / 20 agents | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Original Hermes | 164 | 814 | 1,627 | 3,252 |
| Shared daemon, 32-bit model | 276 | 911 | 1,707 | 3,289 |
| Shared daemon, **int8** | 211 | 847 | 1,642 | **3,219** |
| int8 against Original | +47 (+29%) | +33 (+4%) | +15 (+1%) | **-33 (-1%)** |
| int8 against 32-bit | -65 | -64 | -65 | -70 |

| Working set, MB | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Original Hermes | 188 | 934 | 1,866 | 3,725 |
| Shared daemon, 32-bit model | 319 | 1,050 | 1,966 | 3,767 |
| Shared daemon, int8 | 254 | 986 | 1,900 | 3,720 |

The daemon is 51 MB committed with int8 against 116 MB. At 20 agents memd with int8 used slightly less than
the unpatched original; below about 10-15 agents it still uses more. **Section 23 corrects this:** against original
Hermes with the same deferred import the two are equal at 20 agents. 36 runs: every save stored, no tool errors, peak within 2 MB of the figure after the turns.

## 20. Prefetch over long conversations (`long_prefetch.py`, 5-6 December)

Real model, 26 facts and 8 events (memory limit raised to 8,000 characters in the test profiles), the same 24
messages in one resumed session, 2 runs, no failed turns. Run before section 21, so events counted as standing
memory then, and **the two-tool setup had every event in its system prompt**.

| 48 turns per setup | Two tools, no list | One tool + list | List + prefetch |
|---|---|---|---|
| Correct (46 scored) | 46 | 46 | 46 |
| Model calls | 59 | 71 | 60 |
| Tool calls | 11 | 23 | 12 |
| Uncached input | 13,207 | 24,672 | 17,008 |
| Cached input | 360,191 | 601,237 | 336,215 |
| Output | 2,825 | 2,149 | 2,015 |
| **Total tokens** | 376,223 | 628,058 | **355,238** |
| Total, run 1 / run 2 | 203 / 173 k | 259 / 369 k | 178 / 177 k |
| Input if cached costs a tenth (assumed) | 49,226 | 84,796 | 50,630 |
| Event turns that searched (of 16) | 4 | 16 | 6 |

- Against the list without prefetch, prefetch used 43% fewer tokens in long conversations.
- Against two tools it was level: 6% fewer in total, 3% more with cached input weighted.
- Attached memory after 24 messages: 6 blocks, 2,840 characters (about 710 tokens) in each run, none repeated, across
  23 resumes. That text is replayed on every later turn.
- Follow-up turns about an event already discussed still searched in 4 of 8 with prefetch.
- Two runs of one script; a 24-message chat did not reach compression, so behaviour after compression is untested.

## 21. Past events separated from standing memory

Until now every record in a profile's namespace, events included, counted against `memory_char_limit` (2,200
characters) and was injected in the built-in memory block. With default settings remembering an event could fail once
ordinary memory was nearly full. Now the limit, the block and the approval/consolidation messages cover semantic
records only; events have their own capacity (`episodic_char_limit` in `memd.json`, 100,000), are reached by recall
or prefetch, and can still be corrected and removed. A reset erases both and a Markdown export writes both.

**Consequence:** a setup without prefetch no longer sees past events in its prompt and must search for them, so the
two-tool figures of sections 7, 14 and 20, where events were in the prompt, are not reproduced by this code; section
26 measures what happens instead. Removing or replacing an event under write approval works (looked up among
standing entries first, then events).

## 22. A harder procedure for Prime (`learning_hard.py`, 6 December)

Three house formats chosen by what a change touches (database, credentials or access, anything else) plus a
precedence rule when both apply. 13 training turns (11 stating the format for their own case, 2 without), the real
`/memd-learn review`, then 11 held-out requests that never mention a format, twice, and 2 unrelated questions twice.
Real model; both profiles use memd with two tools; 78 turns, none failed.

| | Learning off | Learning on |
|---|---|---|
| Held-out: database (6) | 0 | 6 |
| Held-out: credentials or access (6) | 0 | 6 |
| Held-out: anything else (6) | 0 | 6 |
| Held-out: both apply, precedence (4) | 0 | 3 |
| **Held-out total** | 0 / 22 | **21 / 22** |
| Unrelated questions | 4 / 4 | 4 / 4 |
| Tokens per held-out turn | 4,412 | 5,049 (+14%) |
| New input + output per held-out turn | 48 | 321 |

The review accepted one rule on 3 validation tasks (0 of 3 without it, 3 of 3 with it). The accepted text states the
three formats and the precedence correctly. The one miss filed an "encrypt the recovery-code column" change as DB.

Limits: the rule was stated outright in the training turns, so this shows that a stated conditional procedure is
captured, selected and applied to new requests, not that a procedure is inferred from outcomes alone. One model, one
procedure. The review's own token use was not measured.

## 23. Against original Hermes with the same deferred import (6 December)

Original Hermes (`f42f579cf8`, tracked files copied) with only the deferred stemmer of section 10 applied, so the
comparison no longer favours the fork for that change. 4 setups, 3 repeats each, 48 runs, medians, scripted model.
Runs were interrupted by computer standby three times and redone or completed; every cell has 3 runs.

| Private committed, MB, at 1 / 5 / 10 / 20 agents | 1 | 5 | 10 | 20 |
|---|---|---|---|---|
| Original Hermes | 164 | 816 | 1,627 | 3,251 |
| Original + deferred import | 163 | 812 | 1,628 | 3,230 |
| Shared daemon, 32-bit | 276 | 914 | 1,713 | 3,303 |
| Shared daemon, int8 | 211 | 848 | 1,645 | 3,230 |
| **int8 against the patched original** | +48 | +37 | +17 | **0** |
| 32-bit against the patched original | +113 | +102 | +85 | +73 |
| Spread between the 3 runs of a cell (original + import) | 2 | 7 | 10 | 22 |

- The deferred import saves 0 to 21 MB in total on original Hermes, inside the spread of its own runs. A memd agent is
  still about 3 MB lighter than an original agent (159.5 against 162.8 MB), but that is not the deferred import.
- So the earlier statement that int8 memd uses less than original Hermes at 20 agents (section 19, -33 MB against the
  unpatched original) is **not supported**: against the patched original it is equal, within the spread.
- Break-even for int8 is therefore about 20 agents; below that memd uses 17-48 MB more.
- 48 runs: every save stored, memd agents always recalled the seeded fact, no tool errors. Daemon: 116 MB (32-bit),
  51 MB (int8).

## 24. Learning from failures and the full cost of learning (`learning_failures.py`, 6 December)

The same three-format procedure as section 22, but no rule is stated anywhere. For each of 11 changes the request
is made plainly, the model answers in its own way (labeled failure), the user replies "No. For that change the note
should have been exactly: <the right line>. Write it again." and the model repeats it (labeled success). Real model,
two profiles, the real `/memd-learn review`, then the 22 held-out requests of section 22 twice over. 96 turns, none failed.

| | Learning off | Learning on |
|---|---|---|
| Training: first attempt right (11) | 0 | 0 |
| Training: after the correction (11) | 11 | 11 |
| **Held-out requests in the right format (22)** | **0** | **0** |
| Unrelated questions (4) | 4 | 4 |
| Tokens per held-out turn | 4,407 | 4,420 |

**This did not work.** The review captured 22 experiences and proposed one rule, but it read "use the requested exact
format ... include only metadata explicitly provided ... do not invent rollback steps, risk ratings, or notification
targets": it generalized from the corrections to the opposite of the three formats. Validation scored 0 of 3 with and
without it, so it was **rejected** and nothing changed. Worked corrections alone were not enough for this review to
infer a conditional procedure; section 22 shows that a stated rule is captured and applied. One model, one procedure,
one review run.

**Cost of learning** (the harness wipes a profile's usage records at every fresh conversation, so only the review
could be read from them; the rest comes from per-turn rows):

| | Tokens |
|---|---|
| Capturing experiences during training, per turn | none measurable (4,416 against 4,407; 4,456 against 4,460) |
| Review: the validation runs, 6 fresh agents (3 tasks, with and without the candidate) | 8,154, of which 2,721 uncached input and 653 output |
| Review: the proposal request | not recorded by Hermes; its payload was the stored experiences, about 4,900 tokens for 22 and 3,200 for 13 (estimated from size) |
| **Review in total** | **about 11,000-13,000** (the second part estimated) |
| Per request afterwards, with a rule active (section 22) | +637 tokens (+14%) |

A review therefore costs about as much as two or three ordinary turns, and an accepted rule costs about 14% more on
each later request in this test.

## 25. Compression, deduplication and edits (`compress_check.py`)

One real agent, scripted model, `task_prefetch` on, one fact asked about repeatedly. Compression is the real
`/compress` path (24 messages became 12, same session).

| Message | Memory attached |
|---|---|
| First question | the fact |
| Same question again | nothing |
| After the fact was edited | the new value only |
| Asked again | nothing |
| After compression | the new value, once |
| Asked again | nothing |

The first exchange survives compression, so the old value of an edited fact can remain in context beside the new
one; the attachment header now says it is newer than any earlier memory text. Compression of a very short history
changes nothing (8 messages in, 8 out), so the check pads the conversation first.

## 26. Final token benchmark, after past events were separated (`heldout.py heldout-final.jsonl`, 6 December)

The held-out questions of section 7, real model, 48 per setup, 192 runs, none failed to run, with the code as
committed (past events outside standing memory, ranking and prefetch changes included).

| 48 questions | Original-style memory | Two tools | One tool + list | List + prefetch |
|---|---|---|---|---|
| Correct | 48 | 46 | 48 | 47 * |
| Model calls | 83 | 106 | 86 | 74 |
| Tool calls | 35 | 61 | 38 | 26 |
| Uncached input | 19,603 | 40,872 | 25,827 | 18,246 |
| Cached input | 376,666 | 532,151 | 335,676 | 288,056 |
| Output | 3,902 | 5,953 | 4,858 | 3,201 |
| **Total tokens** | 400,171 | 578,976 | 366,361 | **309,503** |
| Input if cached costs a tenth (assumed) | 57,270 | 94,087 | 59,395 | **47,052** |
| Tokens per past-event question | 8,460 | **32,900** | 12,308 | 6,342 |
| Event questions that searched (of 8) | 2 | 8 | 8 | 3 |

\* The one "miss" is a correct "it doesn't state an iOS requirement" that the pattern did not accept.

- List + prefetch used 23% fewer total tokens than original-style memory and 18% fewer with cached input weighted
  (section 14, before the separation: 13% and 3%). It was lowest of the four in both runs of this set.
- **Two tools got worse than before the separation** (403k to 579k tokens, 48 to 46 correct). Its events used to sit
  in the system prompt; now it must search for them, and in two of its eight event questions the model went to the
  chat-history search tools and never called `memd_memory` recall, so it found nothing and said so. This is the
  cost of keeping events out of the prompt, which the separation was meant to do, and not a defect of the search.
  Prefetch (the setup that attaches matching memories) does not have it.
- "Original-style memory" here is this fork with its built-in memory, not the upstream checkout.
- Same questions as in sections 7 and 14, and the prefetch cut-off was chosen partly on them: section 12 and
  section 20 are the independent checks.

## 27. Memory extraction and storage quality (`extract_bench.py`, 6 December)

Three ordinary conversations of 19-20 messages (`extraction_data.py`) start from an empty memory. Nobody is asked
to remember anything. Besides durable facts, preferences and events they hold corrections (database, warehouse,
diet, budget), chatter, arithmetic, a hypothetical ("should we use Redis? we haven't decided") and a fake API key.
One long-lived agent process per conversation, as an interactive session; the stored records are then read from the
real SQLite file (memd) or `MEMORY.md`/`USER.md` (original memory) and compared with 24 expected memories. Real model.
Fresh sessions then ask 20 questions about the facts. Setups: **memd**, **original** memory, and each with the
background review forced to fire after every 3 messages without a memory save (**+review**; by default it waits
for 10). Memory off prices the same conversations.

| | memd | original | memd +review | original +review |
|---|---|---|---|---|
| Records stored | 19 | 13 | 26 | 24 |
| Extraction recall (24 expected) | 18 (75%) | 13 (54%) | **21 (88%)** | 19 (79%) |
| Extraction precision (useful / stored) | 18/19 (95%) | 13/13 (100%) | 23/26 (88%) | 23/24 (96%) |
| Placed user vs project correctly | 13/17 (76%) | 9/12 (75%) | **18/19 (95%)** | 8/17 (47%) |
| Events kept as events (3) | 1 | 0 | 2 | 0 |
| Corrections done: new in, old gone (4) | 2 | 1 | 2 | 2 |
| Duplicate rate (near-identical records) | 0% | 0% | 8% | 12% |
| Pollution (matches a do-not-store pattern) | 0% | 0% | 4% | 0% |
| Right answers in fresh sessions (20) | 16 (80%) | 13 (65%) | **18 (90%)** | 17 (85%) |
| Total tokens, 3 chats, memory on vs off | +63% | +48% | +132% | +107% |
| Of the extra: uncached input / cached input | +2.8k / +177k | +1.8k / +137k | | |
| Background review jobs run | 0 | 0 | 12 | 11 |

Memory off: 287,074 tokens for the three conversations. Retention control, same questions with memory off: 1 of 20
(an answer that echoed the question).

What it shows:
- **No junk was stored by default.** The arithmetic, chatter, API key, Redis musing and trivia never appeared in
  either default setup. With the review: one trivia record ("User has a cat"), and nothing invented. Every record
  was checked against the conversation by hand and was accurate (dates such as "Tuesday, December 1" are correct
  readings of "last Tuesday").
- **By default no review ran at all.** The model saved on its own, which resets the review's 10-message counter. What
  was missed by default was mostly events (the failed deployment, the cancelled Rome flight) and parts of the
  third conversation (the trip, partner, passport).
- **The review recovers most of that** (recall 75% to 88% for memd) but writes stale and duplicate records: memd kept
  "uses PostgreSQL" next to "migrated to MongoDB" and "User is vegetarian" next to "pescatarian"; original +review
  stored the pescatarian fact five times. Correction accuracy did not improve (2 of 4).
- **Placement:** original memory put every fact in the user profile except in its +review run of conversation C; memd's
  `memd_memory` writes (target and kind arguments) put project facts and events in the right place 95% of the
  time with the review. memd's native-tool writes (`assistant_tool`) put project facts in the user profile.
- **Events:** only memd can store an event as an event, and only through `memd_memory`; the native `memory` tool has
  no such option.
- **Cost:** the extra tokens are almost all cached input (each added call replays the conversation, and the memory
  tools and block are in every request). Extraction itself adds nearly no output. The forced review roughly doubles
  the memory-off cost.
- **Retention without memory:** original memory answered 3 of its 13 correct answers by searching the earlier chat
  transcript, not from memory (10 of 20 from memory alone against memd's 15 of 20 without review).

Limits: one run per setup and conversation (stochastic, 3 conversations, 24 expected facts), regex matching of
expected facts, a forced review frequency that is not the default, and one model. The extracted counts are small enough
that 10-point differences are single records.

## 28. Write checks, selective review and a better Prime proposal (7 December)

New conversations D, E and F (a UX designer, a kitchen renovation, a speech-recognition PhD student; 26 gold memories,
nothing asked to be remembered, none used to choose a rule or threshold). One run per arm, so differences of a
record or two are noise. `base` = the code before these changes (git worktree of 4ece59450b, write checks off, review due
every 10 messages), `base+review` = the same with the review due every 3, `new` = write checks, memory-target text, and
`memory.selective_review` with the review due every 3, `original` = built-in file memory.

| | original | base | base+review | new, first run | **new, after fixes** |
|---|---|---|---|---|---|
| Records stored | 18 | 21 | 22 | 30 | 21 |
| Recall (gold remembered, of 26) | 25 | 17 | 25 | 25 | 25 |
| Corrected: new value in, old gone (of 3) | 3 | 0 | 1 | 0 | 2 |
| Redundant records | 0 | 0 | 1 | 3 | 0 |
| Records matching do-not-store | 0 | 1 | 1 | 3 | 2 |
| User / project placement right (of 22 judged) | 18 | 13/15 | 12 | 19 | 16 |
| Events kept as episodic (of 3) | 0 | 2 | 1 | 1 | 1 |
| Retention in fresh sessions (of 20) | 20 | 17 | 20 | 20 | 19 |
| Tokens over the memory-off conversation | +110% | +114% | +135% | +182% | **+215%** |

What the first run showed: the review stored its corrections and rewordings with `memd_memory remember`, which skipped the
checks, and filed one fact under both `user` and `memory`, so the nearest-entry search never saw the old value. The fixes
(checks also apply to those writes; both targets are searched; "supersedes" counts as correction wording) raised corrections
from 0/3 to 2/3 and removed the duplicates.

**Not achieved: lower token cost.** The new arm used more tokens than base+review (452k against 283k over the three
conversations), with more main-model calls in the conversations themselves, not only in the reviews (2 review jobs per
conversation). Token totals vary by tens of thousands between runs of the same arm, and almost all of them are cached input,
so this is one noisy run; but there is no evidence here that selective review saves anything, and its gate only removes
reviews, which were few. Event classification (1/3) and pollution (2 records) did not improve either; "did not store an
event as an event" is the weakest result.

Measured separately without a chat model (`similarity_eval.py`, 54 hand-written pairs): the rule caught 9 of 12 reworded
repeats, 10 of 14 changed values, and merged one wrongly (a different person's diet). Embedding distance alone cannot separate
these; distance, word overlap, value conflicts and correction wording together can.

**Prime, learning from failures (section 24 repeated).** Same data and 96 turns. Experiences are now grouped into
conversations and the proposal prompt explains failure-and-correction pairs. The review proposed a conditional rule with
precedence (security before database) and templates from the corrected outputs; validation accepted it.

| | Learning off | Learning on |
|---|---|---|
| Held-out requests in the right format (22) | 0 | **22** (before the change: 0) |
| Tokens per held-out turn | 4,444 | 4,804 (+8%) |
| Review: main-model calls, tokens | n/a | 6 calls, 8,555 |

One model, one procedure, one run; the prompt change was made after seeing the first result of this same experiment.

## 29. Memory quality over twelve sessions (`multi_session.py`, 7 December)

One profile, twelve short sessions (about 4 messages each, a fresh process per session, nothing wiped), facts that change:
PostgreSQL 14 to 16, team 5 to 7 to 8, CI CircleCI to GitHub Actions, editor Neovim to Zed, standup 9:30 to 10:00, manager
Okafor to Silva, a customer's SLA 99.9% to 99.95%; two incidents (an expired certificate, a full staging disk); chatter and
a repeated fact. 15 gold memories, 8 questions in fresh sessions at the end. One run per arm; real model; nobody asks to remember.

| | base (default review every 10) | new (checks + selective review every 3) |
|---|---|---|
| Gold memories present (of 15) | 15 | 15 |
| Outdated value left behind | 1 (the old 99.9% SLA) | 0 |
| Redundant records | 1 | 0 |
| Incidents kept as events (of 2) | 0 | 2 |
| Records after 12 sessions | 15 | 17 |
| Fresh-session questions answered (of 8) | 8 | 8 |
| Review jobs run | 0 | 2 |

Record counts after each session: base 3, 4, 7, 8, 8, 9, 11, 13, 14, 15, 15, 15; new 3, 6, 9, 10, 10, 11, 13, 14, 15, 16, 17, 17.
Both stayed small and neither stored the chatter. The new arm kept the standing facts current and filed the two incidents as
events (they leave the system prompt), at the price of two more records. With one run per arm, and only one stale value and one
redundant record separating them, this is consistent with the checks helping but does not prove it.

## 30. Where the extra tokens came from, ablation, false merges and a new procedure (7 December)

**The 59.7% regression (section 28) was run-to-run variation, not the new code.** Traced re-run of conversations D-F
(`extraction_trace_worker.py`, `ablation_report.py`, one repeat per arm; a second repeat was cut short and is not used):

| Per conversation, mean of 3 | memory off | base+review | write checks only | selective review only | both (new) |
|---|---|---|---|---|---|
| Main model calls | 18.3 | 27.0 | 28.7 | 27.3 | 27.0 |
| Rounds that called a memory tool | 0 | 8.7 | 10.3 | 9.0 | 8.7 |
| Review tokens | 0 | 41,686 | 27,408 | 39,618 | 22,885 |
| Extra tokens over memory off | | +120,451 | +119,266 | +124,700 | **+106,172** |

- The extra model calls equal the memory-tool rounds (8.7 for 8.7). The model's own saves are the whole difference;
  write-check replies appeared 0-2 times per conversation, so they do not trigger retries.
- Extra main-loop tokens split into about 61-73k on turns with a memory call (about 7k per extra call, since each call
  re-reads the chat) and about 18-19.6k on other turns (a larger prompt). The new arm's prompt costs about 1.6k more per
  conversation than base+review (longer tool text, stored entries).
- In section 28's run the new arm made 90 calls against 76 for base+review; that is how often the model chose to save,
  and it differs between identical-code runs. The ablation does not isolate a single cause of review tokens: checks only
  (27k) and both (23k) were lower than base (42k), selective only (40k) was not. One repeat each.
- Quality on the same runs: recall 25/26 (base) against 26/26 (the other three); redundant records 2 against 0-1;
  corrections done 0/3 (base), 1/3 (checks), 2/3 (selective), 2/3 (new); placement 15/22 (base), 22/23, 19/23, 21/23.
  Single runs, small counts.

**False merges and contradictions** (`false_merge_eval.py`, real embedding model, no chat model). The committed rule
falsely merged 5 of 30 pairs that shared a sentence shape but were different facts (for example "The mobile app is
written in Kotlin" and "The backend is written in Kotlin"; distance 0.256). The embedding cannot separate these from
rewordings, so the rule now also requires that the two texts do not each carry a subject word the other lacks, and
flags a same-slot different-value pair ("Standup is at 9:30"/"at 10:00") as a conflict even when the texts are far apart.
Tuned on the first 30+20+12 pairs, then tested on 48 pairs written afterwards (`false_merge_eval.py held-out`):

| Held-out, 48 pairs | Result |
|---|---|
| Different facts wrongly merged or replaced | 0/25 (2 got a harmless conflict warning) |
| Reworded repeats caught | 6/9 (the rest are stored twice) |
| Corrections replaced | 6/6 |
| Contradictions without a change word flagged | 6/8 |

Cost: the repeat catch rate on the tuning set fell from about 16/20 to 15/20. This rule change was checked only
offline and by two small tests (`memd/tests/test_write_checks_rule.py`); it was **not** run through the model benchmarks.

**Learning on a completely new procedure** (`learning_new.py`; release announcement lines with a hidden rule never used
during development; 11 failure-then-correction pairs, no rule stated; 12 held-out requests twice):

| | Prime off | Prime on |
|---|---|---|
| Held-out lines in exactly the right format | 0/24 | 15/24 |
| Customer-visible changes | 0/6 | 6/6 |
| Internal changes | 0/6 | 6/6 |
| Breaking changes / breaking and customer-visible | 0/12 | 3/12 |
| Unrelated questions answered | 4/4 | 4/4 |
| Tokens per held-out request | 4,467 | 4,870 (+9%) |

In all 9 misses with Prime on, the model recognised the breaking-change format: 8 asked for the migration date,
which the request does not contain, and 1 wrote a placeholder date. That is arguably right, but it counts as a failure under the strict check. Full
cost of learning: 11 correction turns 49.4k tokens, the review 8.6k tokens (6 calls), plus 9% on later requests.
A request class that is answered right saves about one failure-plus-correction (about 9.0k tokens against 4.9k), so
the teaching cost of about 58k is repaid after roughly 14 right answers. One run; the earlier Prime procedures are in
sections 22-24.

Not done: a second ablation repeat, and the repeat of the final comparison against original Hermes (section 26).

## 31. Removing the model's own saves: background-only and batched extraction (7 December)

Pilot on conversations D-F, one run per arm, real model, nothing asked to be remembered. New setting
`memory.save_mode: background` replaces the system prompt's save guidance with a note that a background review saves
for the model; the memory tool stays in the tool list (the review fork inherits the parent's tool list for prompt-cache
parity). Review is selective (only when something is unsaved). `cur` = the model saves and the review runs every 3
messages; `bgN` = background only, review every N messages. Memory-off tokens come from section 30's run.

| Per conversation | cur | bg1 | bg3 | bg5 | bg8 |
|---|---|---|---|---|---|
| Main model calls (memory off 18.3) | 27.0 | 18.3 | 18.3 | 18.3 | 18.3 |
| Memory calls by the model | 8.7 | 0 | 0 | 0 | 0 |
| Review tokens | 45k | 149k | 66k | 37k | 30k |
| **Extra tokens over memory off** | +127k | +170k | +86k | **+58k** | **+51k** |
| Recall (of 26, all 3 conversations) | 26 | 24 | 25 | 23 | 23 |
| Corrections done (of 3) | 1 | 0 | 0 | 2 | 2 |
| Redundant records / records | 0/31 | 12/44 | 9/33 | 0/11 | 1/13 |
| Events kept as events (of 3) | 2 | 1 | 1 | 0 | 0 |
| Placement right | 20/23 | 16/21 | 16/22 | 15/20 | 14/20 |
| Fresh-session answers right (of 20) | 20 | 19 | 20 | 18 | 19 |

- The model followed the instruction: no memory calls of its own in any background arm, so the extra inference rounds
  of section 30 are gone. The larger prompt still costs about 21k per conversation in every memory arm.
- Reviewing after every message (bg1) or every 3 (bg3) writes many near-copies (12 and 9 redundant), because each pass
  extracts again what the previous one saved; cost is above the batched arms.
- Batches of 5 and 8 cut the extra tokens by 54% and 60% against `cur` with no duplicates, but recall fell by 3 of 26,
  all 3 events were stored as ordinary facts, and placement of user and project facts was weaker (15/20 and 14/20 against
  20/23). They store about a third as many records (11-13 against 31).
- Not supported by this pilot: that batching is free of quality loss. One run per arm; differences of 1-2 items are not
  meaningful. The next step is a larger held-out run of `cur` and `bg5` against original Hermes, which was not run.

## 32. Review context and a session-end review, batch of 5 (7 December)

Three changes, all behind `memory.selective_review` (`agent/review_context.py`): the review prompt lists the stored
entries and names the last message an earlier review covered; it tells the reviewer to write incidents as one dated
sentence; and a review is queued when a session ends if statements arrived after the last check (the queue is
durable, so it runs even if the process exits). Re-run of `bg5` on D-F, one run, compared with section 31's `bg5`.

| `bg5`, conversations D-F | before | with the three changes |
|---|---|---|
| Recall (of 26) | 23 | 25 |
| Fresh-session answers right (of 20) | 18 | 20 |
| Corrections done (of 3) | 2 | 1 |
| Events kept as events (of 3) | 0 | 1 |
| Redundant records / records | 0/11 | 3/20 |
| Placement right | 15/20 | 13/22 |
| Review tokens (3 conversations) | 110k | 145k |
| Review jobs / review model calls | 9 / 20 | 11 / 26 |

- The trailing fact is now saved ("always run experiments with seed 42", message 17 of 19). Missed this time: the
  OOM incident of message 5, which the reviewer judged not worth saving even with the incident instruction.
- Costs more, as expected from a longer prompt and one more review per conversation: about +12k tokens per
  conversation, so about +70k over memory off against +58k before.
- It did not remove the near-copies. The stored list shows the reviewer adding a longer version of an entry already
  there ("Kenji is a second-year PhD student ..." three times) instead of replacing it. The write check treats a
  longer text that contains the stored one as a repeat or new, not as an extension to replace. That is the next fix.
- Placement and corrections did not improve. One run each; 1-2 item differences are not meaningful.

## 33. Memory-writing fixes and when a review should stop (7-8 December)

All runs: `gpt-6-luna` on the Codex provider, custom procedural learning off, made-up conversations, reviews (periodic
and session-end) finished before scoring and their cost included, one run per arm and conversation.

### 33.1 Fixes made before the comparison (measured)

- **Lost budget corrections (conversation E).** The review asked for `replace`; an unattended review only stages
  `replace`/`remove` for approval, so 3 proposals sat in `pending/memory` and the old $18,000 stayed. Reviews are now
  told to `add` "now X, changed from Y", which the write checks apply; batched adds go through the same checks
  (`da21bd624d`).
- **Instructions reaching the model.** Request dumps showed the stored-entry list and class rules in all 4 reviews.
  The "an earlier review already covered ..." line was missing, dropped by the durable queue; it now arrives.
- **One fact per entry** (`056edbddfd`). On E: 10 single-fact records instead of growing bundles.
- **Scorer** (`3f3cd89f4f`). A record now counts once; bundles, near-copies, repeats, outdated and irrelevant records are
  counted. The previous build, which had scored 26/26 on D-F, had 12/26 with one fact per record, precision 0.61 and
  15 bundles in 18 records.
- **Event/Fact class** (`47b1763ca6`). The stated prefix decides the stored kind (tested through the real daemon).
- **Rerun with these fixes.** D-F: 26/26 recall, precision 0.96, 3/3 corrections, tokens 436k against 412k for original
  Hermes (+6%). Held-out G-L: 55/59 for both, 791k against 876k (-10%).
- **Stopping after any applied write** was tried first and rejected: review calls 71 -> 35, but recall 81 -> 73 of 85
  and corrections 9 -> 7. Output per review fell from 90-170 to often 35-40 tokens: the model sent one `add` and
  expected another turn.

### 33.2 Four architectures (commit `61a4d09483`, conversations D-L)

These letters are not the ones of 33.1's runs or of `compare-def-33.jsonl` / `compare-ghl-33.jsonl`.

| Arm | Meaning |
|---|---|
| A | Original Hermes, upstream `f42f579cf8`, unmodified |
| B | Background-only saving every 5 messages, `memory.review_stop: reply` (the review ends when the model says so) |
| C | Same, `batch`: also ends after an applied batch of two or more writes |
| D | Same, `single`: exactly one model reply, asked to hold every write |

B, C and D run the same code and differ in that setting. C and D also tell the reviewer not to call `memd_memory`,
which the review fork cannot execute; D adds the instruction to extract everything in its one reply.
Log: `stops-33.jsonl` (36 of 36 rows, no HTTP 429). One first attempt (D, conversation F) timed out after two hours
and was rerun from a wiped profile. All 33 / 32 / 33 review jobs of B / C / D completed.

| Sum over 9 conversations | A | B | C | D |
|---|---|---|---|---|
| Total tokens | 1,340,166 | 1,365,566 (+2%) | 1,178,642 (-12%) | 1,080,285 (-19%) |
| Uncached input | 180,709 | 224,968 (+24%) | 202,056 (+12%) | 201,727 (+12%) |
| Cached input | 1,147,904 | 1,127,936 (-2%) | 964,992 (-16%) | 867,328 (-24%) |
| Output | 11,553 | 12,662 (+10%) | 11,594 (+0%) | 11,230 (-3%) |
| Main model calls | 249 | 179 | 174 | 175 |
| Review model calls | 2 | 75 | 51 | 33 |
| Review jobs | 0 | 33 | 32 | 33 |
| Review tokens | 10,908 | 453,314 | 306,537 | 201,692 |
| Recall (of 85) | 74 | 78 | 77 | 75 |
| Recall, one fact per record | 68 | 76 | 74 | 72 |
| Records / precision | 69 / 0.99 | 81 / 0.95 | 80 / 0.93 | 79 / 0.91 |
| Records holding several facts | 9 | 11 | 8 | 11 |
| Corrections applied (of 9) | 9 | 8 | 8 | 6 |
| Outdated / duplicate / irrelevant records | 0 / 0 / 1 | 1 / 0 / 3 | 1 / 2 / 3 | 3 / 0 / 4 |
| Right store | 27/67 | 56/70 | 49/70 | 51/68 |
| Events stored as events (of 9) | 0 | 8 | 7 | 5 |
| Fresh-session answers (of 56) | 48 | 46 | 48 | 47 |
| ... on events (of 9) | 4 | 3 | 4 | 4 |
| Median seconds per turn | 3.6 | 2.8 | 2.9 | 2.6 |
| Wait for reviews after the last turn (s, all conversations) | 0 | 32 | 18 | 14 |

Mean turn time is not reported: single turns of over 20 minutes and the timed-out attempt (probably the machine
sleeping) dominate it.

**Read from the table**
- D made one model call for every review job. Its review tokens are 55% below B's and its total 21% below B's.
- Total tokens against original Hermes: B about even, C -12%, D -19%. Uncached input is higher than A in all three
  (+12% to +24%); the saving is all cached input and output.
- D's three unapplied corrections: one changed value was never extracted (L, invoice terms); one old value had been
  filed under `user` and the new one under `memory`, which the checks do not compare (J); one pair in the same store
  was not recognised as a correction (K). B and C each missed the same-store kind once (H, sprint length).

**Noise.** B behaves like the build of 33.1's rerun, which recalled 81/85 with 1,227k tokens; today's B had 78/85 with
1,366k. So differences of about 3 facts or 11% of tokens can arise with no change. Recall of B, C and D (78, 77, 75)
and all fresh-session totals are inside that; the review-call counts are not.

**Hypotheses, not tested**
- D may lose slightly more corrections and facts than B and C. One run cannot tell; repeating the comparison would.
- If cached input were billed at a tenth of uncached input and output at six times, D would cost about the same as A
  (-2%) and B about 14% more. The Codex account used here has no per-token price, so this is only an illustration.
- Filing a correction in the same store as the value it replaces, or comparing across both, should recover J-type
  losses. Honouring a per-operation `target` inside one batch would let D file both stores in one call (the model has
  tried to; the call-level `target` wins today).
- Event questions are weak in every arm (3-4 of 9). In B-D events are kept out of the startup prompt and prefetch was
  off; turning prefetch on might help. Retrieval was not changed.

## 34. LLM-driven reconciliation (8 December)

### 34.1 What was built

`memory.review_reconcile: heuristic` (default, unchanged behaviour) or `llm`. `llm` needs hermes-memd and
`memory.selective_review`. Code: commit `845f7313c4` (`agent/review_reconcile.py` is the core; also
`agent/agent_init.py`, `background_review.py`, `review_context.py`, `review_jobs.py`, `review_scheduler.py`,
`hermes_cli/config_defaults.py`, `memd/clients/python/native_store.py`, `memd/tests/test_reconcile.py`,
`website/docs/user-guide/features/memory.md`). Harness: commit `529dbd7b83`. Nothing was pushed or merged. The
daemon, embedding model, retrieval ranking, batch size and context formation were not changed.

One review: the new user messages of the batch and the stored memories related to them (both stores, facts and
events, hybrid search per message, plus recent writes; at most 60 records / 4,000 characters) go into one model call,
which replies with JSON operations `insert / update / enrich / skip / conflict`. No tool is added, so the request
keeps the prompt-cache prefix.

Decisions:
- **No Rust change.** The revision check is a content pin: an update names the exact text it replaces and fails as
  stale if that changed meanwhile.
- **History** is kept in `metadata.history`. Superseded rows would still load into the standing memory block.
- **Guards:** an update, enrich or conflict naming an unknown ID becomes an insert; every operation needs a new user
  message as its source; an enrich that loses a number becomes an insert; exact duplicates are skipped; a conflict
  adds an `Unconfirmed:` entry and leaves the old one. There is no delete operation.
- **Progress** advances only after every operation is stored; an unusable reply or a stale write retries the job.
- **Approval, a difference from original Hermes:** unattended updates and enrichments apply directly (history kept),
  whereas upstream stages an unattended `replace`. The heuristic mode also replaces inside `add`.
  `memory.write_approval: true` stages every operation for approval.

### 34.2 Checks before the comparison

- **Tests:** `memd/tests/test_reconcile.py`, 10 cases against a real daemon (named records only, no weak overwrite,
  concurrent change, malformed reply, restart and repeated job, approval staging, capacity, bounded candidates). Among
  58 related existing files two tests fail, also without this change (`test_write_checks.py::
  test_repeat_correction_conflict_and_event_are_told_apart`, `test_memory_tool.py::...test_deduplication_on_load`),
  and one failed once under load, then passed three times. Run with pytest directly: the checkout's `.venv` is
  stale, so `scripts/run_tests.sh` did not run.
- **Candidate recall** (`candidate_recall.py`, no model calls, 140 memories, recent-writes tier off): the memory a
  new statement changes was shown for 20/20 single messages, 19/20 in a batch of five with one change, 18/20 with
  five changes at once (12/20 if the batch is searched as one text).
- **Pilot** (conversations P, Q): the first run overwrote an $18,000 budget with a figure that was only being
  considered. The update/conflict wording of the prompt was tightened; three reruns stored it as `Unconfirmed:` and
  kept the old value. U-W had been written before the pilot and were not changed.

### 34.3 Four architectures, two repetitions

| Arm here | Script arm | Meaning |
|---|---|---|
| A | A | Original Hermes, upstream `f42f579cf8` |
| B | B | Background saving every 5 messages, review ends when the model says so |
| C | D | Same, one model reply, heuristic reconciliation |
| D | R | Same, one model reply, `review_reconcile: llm` |

GPT-6 Luna through `openai-codex`, procedural learning off, fresh profile per conversation, nobody asks to save.
Conversations D-L (section 33) and U, V, W (new, with stored memories to correct). 12 conversations x 2 repetitions =
24 runs per arm; all review jobs finished before scoring, none failed permanently, and their cost is included.
A third repetition was dropped at the user's request after a usage limit.

**Reruns.** One D run died on the usage limit and was rerun. Four other runs had chat messages answered with a
provider error (A: two, B: one, C: one; D: none); they were rerun and the table uses the reruns. With the original
four, recall would be A 209, B 218, C 219, D 231 and corrections 25, 22, 23, 29. The change that matters is B on
conversation W: 10/11 facts originally, 6/11 in the rerun, with all its review jobs completed both times.

| Sum over 24 runs | A | B | C | D |
|---|---|---|---|---|
| Total tokens | 3,321,084 | 3,415,693 (+3%) | 2,789,449 (-16%) | 2,711,452 (-18%) |
| Uncached input | 596,382 | 667,559 (+12%) | 555,212 (-7%) | 571,351 (-4%) |
| Cached input | 2,695,296 | 2,714,624 (+1%) | 2,204,800 (-18%) | 2,104,832 (-22%) |
| Output | 29,406 | 33,510 (+14%) | 29,437 (+0%) | 35,269 (+20%) |
| Cost units (assumed, see below) | 1,042,348 | 1,140,081 (+9%) | 952,314 (-9%) | 993,448 (-5%) |
| Main model calls | 627 | 454 | 455 | 437 |
| Memory tool calls by the main model | 214 | 46 | 47 | 32 |
| Review jobs / review model calls | 0 / 4 | 85 / 179 | 80 / 80 | 86 / 86 |
| Review tokens / per call | 22,028 / 5,507 | 1,102,224 / 6,158 | 484,172 / 6,052 | 525,700 / 6,113 |
| Median seconds per turn | 4.1 | 3.1 | 2.9 | 2.9 |
| Wait for reviews after last turn, median / max (s) | - | 2 / 34 | 0 / 6 | 2 / 8 |
| Agent / daemon RAM at end, median (MB) | 201 / - | 202 / 135 | 202 / 135 | 201 / 136 |
| Recall, as scored (of 234) | 209 | 214 | 219 | 231 |
| Recall, hand-checked | 209 | 215 | 219 | **233** |
| Corrections, as scored (of 30) | 24 | 21 | 23 | 29 |
| Corrections, hand-checked | 24 | 21 | 25 | **30** |
| Outdated values left, hand-checked | 5 | 9 | 5 | **0** |
| Records / precision as scored | 200 / 0.94 | 236 / 0.89 | 226 / 0.92 | 239 / 0.95 |
| Duplicate / repeated / irrelevant records | 2 / 2 / 3 | 6 / 0 / 11 | 1 / 2 / 8 | 0 / 3 / 8 |
| Records holding several facts | 28 | 37 | 34 | 24 |
| Right store | 108/189 | 139/194 | 153/197 | 196/209 |
| Events stored as events (of 24) | none (no such kind) | 21 | 19 | 22 |
| Fresh-session answers right / answered (148 asked) | 128/146 | 129/146 | 125/147 | 128/145 |

**Cost units** = uncached + cached / 10 + 6 x output. The Codex account has no per-token price, so these weights are
an assumption. Fresh-session questions with an empty reply (failed request) are left out. Mean turn time is not
reported (provider timeouts dominate it).

**Hand checks.** Two kinds of scoring error were corrected: Swift and Kotlin stored as two records counted as a
miss, and "Common Voice ... replacing LibriSpeech" counted as an outdated value. Every missed fact with a partial
text match was read; misses without one were not. Precision is not hand-adjusted.

By repetition and by conversation set (hand-checked):

| | A | B | C | D |
|---|---|---|---|---|
| Recall, repetition 1 / 2 (of 117) | 105 / 104 | 103 / 112 | 110 / 109 | 116 / 117 |
| Corrections, repetition 1 / 2 (of 15) | 11 / 13 | 10 / 11 | 11 / 14 | 15 / 15 |
| Total tokens, repetition 1 (thousands) | 1,650 | 1,652 | 1,456 | 1,352 |
| Total tokens, repetition 2 (thousands) | 1,671 | 1,764 | 1,333 | 1,360 |
| D-L: recall (of 170) / corrections (of 18) | 149 / 13 | 157 / 16 | 155 / 16 | 169 / 18 |
| U-W: recall (of 64) / corrections (of 12) | 60 / 11 | 58 / 5 | 64 / 9 | 64 / 12 |

**D's reviews:** 86, no unusable reply, no retry, no rejected operation. 220 writes, all committed: 186 inserts, 29
updates, 5 enrichments, no conflict; 40 skips. Prompt about 3,500 characters; 5.3 candidates on average, 12 at most.

### 34.4 Failures, by stage (arm D)

All 34 updates and enrichments were read. No false merge and no wrong value was found.

| Stage | Found |
|---|---|
| Candidate retrieval | No correction failed. The stores are small, so this is a weak test; see 34.2 |
| Extraction | One fact never stored (secrets in Vault). Stored but should not be: an unagreed suggestion once, a passing complaint once |
| Reconciliation | "Runs three times a week" became "swimming instead of running for the rest of the winter" (both repetitions): a temporary change replaced a lasting habit. One budget update dropped "this spring". Old text is in history in both cases |
| Atomicity | One record holding three facts, written by the main model's own memory call, was updated in place, not split. It was stored as an event, so it left the startup prompt and a new session could not answer two questions |
| Validation, persistence | None |
| Later retrieval | All 17 wrong fresh-session answers were about facts that are stored |

For A, B and C reviews were not traced in enough detail to separate extraction from reconciliation. Their outdated
values are cases where old and new, or only the old value, remained.

### 34.5 Against the targets

| Target | Result |
|---|---|
| About one model call per review | Met: 86 calls for 86 jobs |
| No unnecessary memory writing by the main model | Not met: 32 memory calls remain (C 47, A 214) |
| Corrections at least as good as original Hermes | Met: 30/30 against 24/30 |
| Precision comparable to original Hermes | Met: 0.95 against 0.94 |
| Better reconciliation than heuristic BG5 | Met in both repetitions: 30 against 25 corrections, 0 against 5 outdated values |
| No more destructive merges or information loss | No false merge seen; two minor losses of detail, recoverable from history |
| Total tokens no worse than single-call BG5 | Met: -3% overall (-7% and +2% by repetition); with the assumed prices +4% |
| Less uncached input | Not met against C (+3%); 4% below A |

**Recommendation.** `llm` was better than `heuristic` on corrections, outdated records, recall and store placement,
at about the same cost, in both repetitions. That justifies offering it as an option, not yet making it the default:
two repetitions, one model, small stores, conversations written by the implementer, and the approval difference in
34.1 is a product decision. Before changing the default: a run with large seeded stores (where candidate selection
matters), conversations written by someone else, and that decision.

**Limits.** Pattern-based scoring; U-W were written by the implementer; one prompt change after the pilot; arms ran
in parallel, which affects timing; no conflict case arose in the comparison (only in the pilot and tests); explicit
remember and forget were exercised in the pilot and handled by the main model, not by reconciliation; other models,
procedural learning and the interactive screen were not tested.

**Reproducing.** `EXTRACT_WORKER=extraction_trace_worker.py EXTRACT_LOG=cmp34-r1-<arm>.jsonl extract_bench.py
D,E,F,G,H,I,J,K,L,U,V,W <arm>` for script arms A, B, D, R, twice (`r1`, `r2`), then `compare_report.py <logs>`.
Raw rows in `E:\AI_Project_Sem3\bench-tmp\remaining\`: `cmp34-r*.jsonl` (as run), `cmp34-fix-*.jsonl` (the four
reruns), `cmp34-final\` (the set tabulated here), pilot `pilot-reconcile*.jsonl`.

## 35. Consolidated configuration (8 December)

The retained features were combined in `memd/optimized/` for the first time; no benchmark was run. Combining them
broke background extraction (with the one-tool surface), contradicted background-only saving (tool description) and
let `memd_memory` remember bypass write approval; all three are fixed and covered by
`memd/tests/test_optimized_config.py`. Smoke test and test results, differences from original Hermes and open issues:
`TEAM_A_README.md`, sections 1-6. Raw output of the last (rate-limited) smoke run:
`E:\AI_Project_Sem3\bench-tmp\remaining\smoke-optimized.out`. A full repeat on 9 December
(`smoke-optimized-rerun.out`) ran on the 32-bit model, because the `quant-models` folder of section 8 was no longer on
disk; the main model made both corrections itself, so no history was kept. After downloading int8 again (same
checksum), another repeat (`smoke-optimized-int8.out`) passed every check: the main model saved nothing itself.

A correction to sections 33 and 34: the fresh-session questions of the original-Hermes arm ran through the installed
`hermes` command, which runs this fork. Its memories were written by upstream code; its answers were not given by it.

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
- "memd uses fewer tokens than original Hermes": without prefetch, totals were even or higher. With list + prefetch
  one repeat was 13% lower than original-style memory, within its run-to-run variation; long chats were not repeated.
- "memd is more accurate": no difference was measurable.
- "The shared daemon uses less RAM than original Hermes": with the 32-bit model it used 73-113 MB more at 1 to 20 agents,
  with int8 17-48 MB more up to 10 agents and the same at 20 (section 23).
- "Lazy imports make memd lighter than original Hermes": the same change on original Hermes saves the same (section 23).
- "memd costs nothing at 10,000 records": saves, search, moves and reclaim work, but startup still reads everything.

Not tested: other models, the interactive screen, large stores with a real model.

## Reproducing

Later scripts: `retrieval_eval.py` (sections 8-9; needs the quantized models), `import_profile.py`, `prefetch_eval.py`,
`heldout.py heldout-repeat.jsonl`.

Scripts are in this folder: `local_measure.py` (sections 1-3, no model calls), `ram_agents.py run 3 1,5,10,20`
(section 3b, no tokens), `save_stress.py 20 5` (add `10000` for the large store), `save_large.py after`, `recall_scale.py` (after `local_measure.py scale`), `subagents.py`,
`subagents_followup.py`, `long_chat.py`, `multi_session.py base,new` (section 29), `ablation_report.py`, `false_merge_eval.py [held-out]`, `learning_new.py run` (section 30), `similarity_eval.py` (section 28), `learning.py run`, `heldout.py`, with shared helpers in `harness.py`.
Local results: `results/`. Raw model rows: `E:\AI_Project_Sem3\bench-tmp\remaining\`.
Sections up to 26 used about 5.1 million tokens, mostly cached, including the excluded learning run; section 33 used
about 10 million more. Section 33.2: `EXTRACT_WORKER=extraction_trace_worker.py EXTRACT_LOG=stops-33.jsonl
extract_bench.py D,E,F,G,H,I,J,K,L A,B,C,D`, then `compare_report.py <log>`; arm A needs the unmodified upstream
worktree named in `extract_bench.py`.
