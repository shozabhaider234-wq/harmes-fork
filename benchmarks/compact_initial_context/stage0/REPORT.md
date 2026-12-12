# Stage 0: offline memory-visibility check

Run on 2026-11-30. **No model calls.** A real `memd.exe` with MiniLM ran on temporary
databases. Script: [`run_stage0.py`](run_stage0.py). Raw numbers:
[`stage0-results.json`](stage0-results.json).

```powershell
.memd-test-venv\Scripts\python.exe benchmarks\compact_initial_context\stage0\run_stage0.py
```

This measures what a model **could see**. It does not show what a model then does, so it
says nothing yet about recall calls, accuracy or provider tokens.

## What was tested

- **Production code, unchanged:** `build_initial_context` (JSON and `compact_readable`),
  `ContextBuilder`, `MemdClient`, the daemon, and `provider.ingest_memory` for the write limit.
- **Simulated, because it does not exist yet:** a "plain" format (one `- fact` line each,
  no ID, score or source) and per-turn fetch ("prefetch").
- **Stores:** *small* is the fixture (10 facts when the base snapshot is built). *Large* adds
  280 same-shaped facts about 40 other projects (290). Each was run with the fixture's
  record-ID tags (such as `scope-atlas-port`, which keyword search can match) and without.
- **Prompts:** 25 fixture fact questions; 10 harder prompts (task requests, rewordings,
  follow-ups); 20 prompts needing no memory (5 fixture, 15 new). The harder and new prompts
  were written for this check.
- **"Answered"** means every required fact appears **whole** in the text.
- **Tokens** are Hermes' rough estimate times 1.25, not a provider tokenizer.

Sanity check: the JSON snapshot at 800 tokens showed 8 of 10 facts and dropped both Atlas
facts, as in the saved E-02 run.

## Results

### 1. The default write limit keeps a store small

Writes through `provider.ingest_memory` (used by `memd_memory.remember` and compaction
extraction) pass the built-in memory store's character limit:

| Target | Short facts accepted before refusal | Fact characters | Limit |
|---|---:|---:|---:|
| memory | 34 | 2,074 | 2,200 (including separators) |
| user | 21 | 1,281 | 1,375 (including separators) |

All 55 as plain lines come to about **1,100 estimated tokens**, without the header. So under
default settings, what these paths write can be shown in full at session start with a budget
of roughly 1,200 tokens. It does not fit in 800.

Exceptions: the limits are configurable (`memory.memory_char_limit`,
`memory.user_char_limit`); records that bypass this path (such as an administrative store or
a record move) are not covered. The 290-fact store here was written directly to the daemon.

### 2. Snapshot

| Store | Format at 800 tokens | Whole facts shown | Fact questions answered |
|---|---|---:|---:|
| Small | JSON (production) | 8 / 10 | 12 / 25 |
| Small | `compact_readable` | 9 / 10, plus 1 cut off | 13 / 25 |
| Small | **plain** | **10 / 10 (247 tokens)** | **20 / 25** |
| Large | JSON | 8 / 290 | 8 / 25 |
| Large | plain | 37 / 290 | 9 / 25 |

The five questions the small plain snapshot misses ask about facts written after it was
built. For a store too big to show, a better format barely helps (8 to 9).

### 3. Per-turn fetch

With plain lines, k=3 and a 150-token budget:

- **Fixture questions:** 25 / 25 answered by the fetch alone, in all four stores.
  It supplied every fact the plain snapshot lacked (5/5 small, 16/16 large).
- **Harder prompts:** 10 / 10 with ID tags and 9 / 10 without (missed "Where does Atlas run
  in prod?"). k=5 got 10 / 10 in all four, at about 111 tokens instead of about 72.
- **JSON at the same settings:** only 12 to 18 of 25.

**Do not read 25/25 as retrieval being solved.** Fixture questions name the project and
property in nearly the stored words. The generated distractors use other project names. One
harder prompt, "What about its port?", names nothing, so its apparent success does not show
that follow-ups work.

### 4. Skipping prompts that need no memory

Target from the plan: the fact reaches the model for at least 95% of prompts that need one,
and at least 90% of no-memory prompts are skipped.

The test is the best cosine similarity from `mode="vector"`. Retrieval already returns it as
the score, so **no daemon change is needed**.

| Threshold | Need memory, let through (of 35) | No memory, skipped: small | large |
|---|---:|---:|---:|
| 0.35 | 35 | 14 / 20 | 12 / 20 |
| 0.45 | 34 small, 35 large | 18 / 20 | 16 / 20 |
| 0.55 | 31 | 19 / 20 | 19 / 20 |

- On the **25 fixture questions only**, 0.55 passes (25/25 let through, 19/20 skipped).
- **With the harder prompts, no tested threshold passes for both store sizes.** 0.45 passes
  small (97%, 90%) but not large (80% skipped). At 0.55 only 89% of memory prompts get through.
- The ranges overlap: lowest fixture fact 0.569, highest no-memory prompt 0.572, harder
  prompts down to 0.36.
- A larger store skips less at the same threshold, because more records can resemble a prompt.
- Requiring two shared words was worse: it let only 3 to 5 of 10 harder prompts through.
- These thresholds were compared on the same prompts they are reported on, so even the
  passing cases are optimistic.

Unknown-fact questions peaked at 0.505.

### 5. Defects and design rules found

1. **A cut-off fact counts as selected.** `ContextBuilder` may clip one record and still list
   its ID in `selected_memory_ids`. This happened in a production JSON snapshot (small store,
   Northstar lineage state) and in several `compact_readable` ones. If a later fetch skips
   every selected ID, the model never gets the full fact: `compact_readable` at k=3 scored
   23 instead of 25. **Skip only facts that were shown whole.**
2. **`inventory` has a size limit.** `MemdClient` rejects responses over 1 MiB. With short
   synthetic records, 1,300 worked and 1,600 failed; at the fixture's about 870 to 910 bytes
   per record the estimate is about 1,150 to 1,200. Completeness checks, and the existing
   write path, call `inventory`. The default write limit stays far below this; stores with
   raised limits or imported records could reach it. It needs paging before that.
3. **The client-side filter works on `inventory` rows:** it dropped superseded, expired and
   episodic records and kept the current one.

### 6. Local latency

Two-namespace hybrid search, median: about 10 ms with the small store and 30 to 50 ms with
290 records across runs; the highest 95th percentile seen was 83 ms. The extra vector search
for the threshold took about 9 to 13 ms (median). Measured over local TCP on one machine.

## Update: the plain snapshot is now built

Later on 2026-11-30, `build_initial_context` gained the `plain` presentation and made it the
default, with a 1,500-token ceiling (1,200 was too low once the header is counted). The
numbers above come from this script's simulation of the format; the script still passes
`json` and `compact_readable` explicitly. A separate live check of the built code, on a real
daemon with no model calls, showed:

- Fixture: 10 of 10 facts listed as complete in 354 estimated tokens, both Atlas facts included.
- 290 facts: partial, 66 of 290, 1,489 tokens.
- Store filled through the write path with very short facts: all 210 listed, 1,280 tokens.
- Replaced, expired and episodic records were left out; a future expiry was kept.
- 1,700 records: the listing failed, and the fallback gave a partial snapshot of 56 facts.

## What this changes

1. **Do first:** build the session snapshot from `inventory` in plain lines. If every eligible
   fact fits, show them all and say so (only about *eligible durable* facts). A budget of
   about 1,200 covers a full default-limit store. The budget is a ceiling: at most about 400
   tokens above today's 800, and the small fixture would use only 247.
2. **Defer per-turn fetch and its threshold.** Under default limits their main use is facts
   written after the snapshot by something outside the conversation. The threshold is not
   reliable yet. Revisit for raised limits or large stores, where the snapshot alone fails.
3. **Still unknown:** whether a complete snapshot stops unnecessary or missed recalls. Only a
   live model test can show that.
