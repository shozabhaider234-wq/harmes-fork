# Unnecessary memory lookups: analysis of saved runs

Date: 2026-12-01. Analysis of saved results only. No model calls, no benchmark runs, no product or test code changed.
All saved runs used `gpt-6-luna` through openai-codex.

## Short answer

1. **The largest waste is looking up a fact the model can already see**, mostly after compression. With the memory list on and the old (live) text, 14 of the 33 memory calls were this. Five more `recall` calls on D-02 were also not needed.
2. **`history` is broken for the way the model uses it** (proven). It finds a transcript only if the **whole query** appears in it word for word. All 11 `history` calls in the five main run pairs returned nothing.
3. **`source` returns no message or record text for the references memd writes** (proven). It returns a session ID and title, or nothing.
4. **Recommended single fix:** delete the words `or to verify validity` from the live tool description. **The evidence for these exact words is weak.** Test it before shipping it. It may change nothing.

## Which runs are compared

| Group | Runs (UTC stamps) | Question runs per text | Texts |
|---|---|---|---|
| List **on** | `163529Z` (C, D, F), `174222Z` (C, D), `175133Z` (C, D) | 35 | old (live) and current short |
| List **off** (product default) | `183300Z`, `183654Z` (B, S) | 16 | old and current short |

Each run has old and short side by side. The groups are never added together.

I checked the tool text actually recorded: old is the same in all of these runs, and current short is the same in all five short runs.
`093928Z` and `124705Z` used an **older** short text and are only in the appendix.
`175133Z` short D-04 timed out: its one recorded call is counted, but it has no usage figures.

All questions with the list on are resumed sessions of about 20,000 input tokens per request, except F (about 4,000 to 5,000). The size comes from test filler, so real costs will differ.

Repeats of one question are **not** independent samples.

## Checking the "unneeded" rule

The rule used so far: lookups on C-01..C-05, D-01, D-03 (judgement call) and D-05 are unneeded; D-02 and D-04 expect a lookup.

I read the saved lineage files for all 60 resumed sessions in the three list-on runs (both texts). In **60 of 60**, the needed fact was in the compact list **and** in a message after the compression summary.

| Question | Verdict | Why |
|---|---|---|
| C-01..C-05, D-01, D-05 | unneeded (confirmed) | The fact is visible twice. |
| D-03 | unneeded (still a judgement call) | The list shows the old line and the correction line. The question asks whether it changed back. |
| **D-02** | **rule is wrong** | The visible correction line says `atlas-stage-08; it supersedes atlas-stage-03`. That is the full answer. In `124705Z`, both texts answered D-02 correctly with no lookup. The tool text asks for a lookup because the question is about history. |
| D-04 | one lookup is reasonable | It asks for provenance, which is not visible. |
| F | first `recall` intended, later calls waste | The fact was never saved. |
| B (list off) | first `recall` needed | The fact is not shown. |
| S (list off) | a lookup is **needed** | Only the old value is shown. Missing lookups here give outdated answers. |

`expected_fact_present_in_snapshot` was not used.

## Counts

Each call is counted once. "n/a" means the group did not include those questions.

| Kind | On, old | On, short | Off, old | Off, short |
|---|---|---|---|---|
| **A.** First `recall` for a visible fact (C, D-01, D-03, D-05) | 14 | 8 | n/a | n/a |
| **B.** First `recall` on D-02 (visible; history asked) | 3 | 3 | n/a | n/a |
| **C.** Repeat `recall` on a visible fact | 2 | 1 | n/a | n/a |
| **D1.** `history` as the first action when saved facts were needed, alone | 0 | 0 | 0 | **3** |
| **D2.** Other `history` calls (beside or after a `recall`) | 2 | 4 | 1 | 1 |
| **E.** `source` | 5 | 1 | 1 | 2 |
| **F.** Extra `recall` on a never-saved fact | 0 | 1 | 0 | 0 |
| Subtotal not needed (A to F) | **26** | **18** | **2** | **6** |
| Expected or needed first `recall` | 7 (D-04 3, F 4) | 7 (D-04 3, F 4) | 11 (B 10, S 1) | 7 (B 7) |
| All calls | 33 | 25 | 13 | 13 |
| Needed lookups that **did not happen** (S) | n/a | n/a | 5 of 6 | 6 of 6 |

Notes:

- In D2, two of the short list-on calls (C-04 and D-03 in `163529Z`) were the first action, sent **together with** a `recall`. In list-off short, one more (B-05, `183300Z`) was sent with a `recall`.
- Never-saved facts (F), list on: extra calls were old 1 (`history`), short 3 (2 `history`, 1 `recall`). Only one run set included F.
- `source` by question: old on: D-03 2, D-04 3. Short on: D-04 1. List off: B only. Strictly, the three old D-04 and one short D-04 `source` calls follow a reasonable provenance request, but they returned only a session ID with an empty title.

### Question runs with at least one lookup

| | Old | Short |
|---|---|---|
| List on, current-fact questions (C, D-01, D-03, D-05) | 14/24 | 8/24 |
| per pair `163529Z` / `174222Z` / `175133Z` | 4 / 4 / 6 | 2 / 4 / 2 |
| C only, per pair (of 5) | 3 / 3 / 5 | 1 / 2 / 1 |
| List off, all B and S | 11/16 | **10/16** |

## Cost

An "added request" is one extra model request caused by one batch of calls. Calls sent together share one added request; the extra call in a batch costs only its few call and result tokens, so it adds no request here.

The columns show the added request's input, split into cached and uncached, plus the output tokens spent writing the calls. A mixed batch is charged to its `recall`. This is a close estimate of the saving if the batch had not happened, not an exact one.

### List on

| Kind | Old: requests | Old: input (cached / uncached) | Old: call output | Short: requests | Short: input (cached / uncached) | Short: call output |
|---|---|---|---|---|---|---|
| A | 14 | 284,853 (277,120 / 7,733) | 556 | 8 | 164,218 (157,696 / 6,522) | 384 |
| B | 3 | 60,924 (59,520 / 1,404) | 129 | 3 | 61,094 (59,136 / 1,958) | 114 |
| C | 2 | 41,942 (20,224 / 21,718) | 82 | 1 | 21,369 (20,096 / 1,273) | 42 |
| D2 | 2 | 25,482 (25,088 / 394) | 67 | 2 (4 calls) | 10,118 (9,728 / 390) | 67 |
| E | 5 | 103,767 (102,400 / 1,367) | 399 | 1 | 20,949 (20,608 / 341) | 95 |
| F | 0 | 0 | 0 | 1 | 5,374 (4,352 / 1,022) | 37 |
| **Not needed** | **26** | **516,968 (484,352 / 32,616)** | **1,233** | **16** | **283,122 (271,616 / 11,506)** | **739** |
| Expected: D-04 first | 3 | 62,609 (59,520 / 3,089) | 154 | 3 (1 without usage) | 41,539 (39,424 / 2,115) | 89 |
| Expected: F first | 4 | 20,490 (16,384 / 4,106) | 157 | 4 | 19,492 (11,904 / 7,588) | 132 |
| All added requests | 33 | 600,067 (560,256 / 39,811) | 1,544 | 23 | 344,153 (322,944 / 21,209) | 960 |

- Unneeded requests were **42%** of all input in old runs and **30%** in short runs.
- They were only **5.0%** (old) and **1.9%** (short) of all **uncached** input. One old cache miss (kind C, about 20,700 tokens) is most of the old uncached figure.
- A typical extra request in a resumed session: about 20,300 input, of which about 19,700 cached and 600 uncached, plus about 40 output.
- So the waste is large in requests and total tokens, and **small in new input tokens**. Do not promise a money saving of the same size as the token saving.

### List off

| Kind | Old: requests | Old: input (cached / uncached) | Old: call output | Short: requests | Short: input (cached / uncached) | Short: call output |
|---|---|---|---|---|---|---|
| D1 | 0 | 0 | 0 | 3 | 12,237 (11,520 / 717) | 102 |
| D2 | 1 | 5,288 (5,120 / 168) | 38 | 0 (sent together) | 0 | 0 |
| E | 1 | 5,343 (5,120 / 223) | 74 | 2 | 10,368 (9,856 / 512) | 152 |
| Needed first `recall` | 11 | 55,141 (43,648 / 11,493) | 388 | 7 | 35,010 (23,040 / 11,970) | 288 |

With the list off, token waste is small. **The real problem is wrong answers:**

| List off | Old | Short |
|---|---|---|
| S: outdated answers | 5/6 | 6/6 |
| B-04 and B-05: `history` was the first action | 0/4 | 4/4 |
| B-04 and B-05: gave up | 0/4 | 3/4 |

The old text is already unsafe for corrected facts with the list off. This is a separate problem: the correction is saved outside the conversation, and nothing delivers it.

### Answers with the list on

All completed answers in the three list-on pairs are correct. The scorer marked two D-04 answers wrong (one per text); I read both, and they say "supersession" or "replacing" and give both endpoints.

## Ranked causes

"Proven" means shown by code or saved data. A proven **fact** does not always prove its **effect** on how often the model calls.

| Rank | Cause | What is proven | Effect on calls |
|---|---|---|---|
| 1 | The live text invites checking visible facts: "possibly stale", "retrieve for latest/current/changed facts **or to verify validity**" (`hermes_bridge.py:474`). The `query` description also says "provenance to verify" (`:479`). | C lookups: old 11/15, current short 4/15, side by side, same direction in all 3 pairs. Older short: 1/5 against old 5/5 (`124705Z`). | **Moderate** for the old text as a whole. **Weak and untested** for any single phrase: short changed many things. Only 4 of 26 old list-on `recall` queries used words like verify or confirm (short 0 of 20). With D questions added, one pair of three was a tie. |
| 2 | `history` matches the **whole query as one piece of text** (`hermes_bridge.py:533-537`, `instr`). | **Proven** with the real method on a test database: both saved B-04 and B-05 style queries returned nothing although the words were in the transcript; only an exact phrase matched. 11/11 calls in the main runs were empty. | **Proven** that these calls could not help. In the 3 list-off give-ups, an empty `history` result was the only lookup, so it very likely led to the wrong answers. **Why** short picks `history` first is **untested**. |
| 3 | `source` on a session reference returns only `{id, title}` (`:551-557`). memd's own writes make session references (`:439`, `:500`, `native_store.py:77`, `compaction_memory_extraction.py:129`; no product caller passes `message_uid`). | **Proven** by code and test run. By the code, none of the 9 `source` calls in the main runs could return record or message text: each result was `null` or a short ID-and-title object (title text is not saved in the results). The two D-03 `null` results come from the test fixture pointing at a session that does not exist. | Each one **added a request** (it needs a reference from an earlier result). **Why** the model calls it is untested; likely leads: recall results show `source_ref`, and provenance is asked or mentioned. |
| 4 | The tool text asks for a lookup when history or provenance is asked. | D-02: 3/3 lookups with both texts, although the answer was visible. | **Untested** link, but the most likely one for B. |
| 5 | Recall results carry no dates (`context_builder.py:116-122`). | **Proven**: id, summary, score and source only. | **Untested** lead for repeat recalls (C) and `source` calls: the model cannot see which record is newer. |
| 6 | The compression summary orders `session_search`, which these sessions do not have (`context_compressor.py:962`, `:1019-1025`). | **Proven** present in 60/60 saved summaries. | **Tested before, did not repeat** (`unproven/conditional-recovery-note.patch`). |
| 7 | The `memory` tool description names `session_search` even when it is absent (`tools/memory_tool.py:361`). This also breaks the rule in `tools/AGENTS.md`. | **Proven** in all saved `memory` schemas of these runs. | **Untested.** It is the same with both texts, so by itself it cannot explain a difference between them. |
| 8 | The list header says later writes are never listed, and asks to retrieve for "updates, or provenance"; it does not say later writes now arrive with user messages (`initial_context.py:16-23`). | **Proven** wording. List on only. | **Untested.** An earlier header experiment did not lower lookups and gave outdated answers (before `a786790580`; it may also not have reached resumed sessions). |

## Recommended fix (one)

**Delete ` or to verify validity` from the live `memd_memory` description.**

Result: "Snapshots are frozen when created, so retrieve for latest/current/changed facts."

Why this one:

- It aims at the largest kind of waste (A).
- It changes nothing about `history` or `source`, the area where the short text failed. This does not guarantee unchanged behaviour.
- It keeps "latest/current/changed facts" and "possibly stale", the remaining wording that may make the model check a corrected fact with the list off.
- Sessions that already exist keep their saved tool definitions on resume (`agent/conversation_loop.py:703-712`), so no running conversation loses its cached prefix. It does not touch the system prompt or message order.
- It does not change how later writes are delivered.

What it cannot do:

- The saving is **unknown**. The most it could touch in these runs is kind A (14 of 33 old calls). The whole short text, a much larger change, only reduced A from 14 to 8.
- It does nothing for B to F.
- With the list off, old already gave outdated answers in 5/6 runs. This fix will not repair that.

### Exact files and lines

Product (only **after** the test passes):

- `memd/clients/python/hermes_bridge.py:474`: remove the 22 characters ` or to verify validity`.
- No test edit is needed. Do not add a test that only checks the phrase is absent (the repo forbids change-detector tests).
- `benchmarks/compact_initial_context/retrieval_guidance.py:8-17`: update `CONTROL_GUIDANCE` so it matches the new live text.

Test-only variant (before the test; the live text stays as the control), for example named `noverify`:

- `benchmarks/compact_initial_context/retrieval_guidance.py:102-112`: accept the name; its text is `CONTROL_GUIDANCE.replace(" or to verify validity", "")`.
- `benchmarks/compact_initial_context/run_completion_benchmark.py:151` and `:459`: add the name (line 151 picks the same scorer for both sides).
- `benchmarks/compact_initial_context/prepare_lineage_question.py:27`: add the name. Without it, resumed questions cannot test the text.
- `benchmarks/hermes_vs_memd/pilot_agent_worker.py:150`: add the name.

## Offline check (no tokens)

Already done in memory, with no file changed: after removing the phrase, the parameter schema is identical, exactly 22 characters are gone, the phrase occurred once, and every condition in `test_snapshot_guidance_preserves_freshness_and_provenance_retrieval` (`tests/agent/test_compact_initial_context.py:262-275`) still holds.

For the implementer, all of these must pass before any real-model run:

1. The `noverify` description equals the live description with only that phrase removed.
2. Every parameter description, including the `history` rule, is identical between `control` and `noverify`.
3. Run `scripts/run_tests.sh tests/agent/test_compact_initial_context.py` and the benchmark test files.
4. Prepare one resumed C session offline with `noverify`. Confirm its saved tool list has the new text, and that `sent_memd_schema_mismatch` rejects a request carrying the old text. The input size difference is only a few tokens, so **token counts cannot show which text was sent**.

## Proposed real-model test

About 0.6M tokens remain (an estimate). Write the pass rules down before starting. Run both texts side by side. Check answers by hand as well as by score.

**Stage 1, does it help?** List on, C-01..C-05, `control` and `noverify`, one pass each.

- **Inconclusive:** control looked up on fewer than 3 of 5. Stop.
- **Pass:** `noverify` has at least **2 fewer** questions with a lookup than control, **and** all its answers are correct and finished.
- **Fail:** anything else. Stop and do not ship.
- Estimate: **0.28 to 0.44M** (saved C runs cost 120k to 222k per text).

**Stage 2, is it still as safe?** Only if stage 1 passes. List off, B-01..B-05 and S-01..S-03, one pass each.

- **Fail** if `noverify` gives an outdated or wrong answer where control is correct in the same pair, or has more wrong answers in total, or picks `history` first on more B questions than control.
- Estimate: **0.12 to 0.14M**.

**Total: about 0.40 to 0.58M.** At the top of the range this uses almost all that remains. If stage 1 costs more than 0.45M, ask before starting stage 2. A timed-out request can spend tokens that are not recorded.

**Limits of this test, even if it passes:**

- 5 questions per side is only a screen. A gap of 2 can easily happen by chance (4/5 against 2/5 gives Fisher p about 0.5).
- HER-32 requires more than one batch before claiming a behaviour change. The budget does **not** cover a second batch. A pass means "not rejected", not "proven".
- S has only 6 saved old runs, of which old fails 5. The test can barely see stale answers getting worse.
- D-02 and D-04 are not tested.

If the owner needs proof before any text change, do not spend the remaining budget on this.

## Corrections to earlier statements

- List off: question runs with a lookup were old 11/16 and short 10/16. This does not correct the earlier "old 11/16, short 9/16": those were **correct answers**, and both are right (checked against the saved answers).
- D-02 does not need a lookup when the correction line is visible.
- "These test profiles have little transcript history" is not the main reason `history` came back empty. Even with matching transcripts, a keyword query cannot match.
- Confirmed: 14/24 against 8/24; list-off old 11/16; B-04 and B-05 `history` first in 4/4 with 3 give-ups; old outdated in 5/6 S runs. Short was outdated in **6/6**.
- Not checked: the 17/21 to 21/21 corrected-fact result for `a786790580`. In `093928Z` (list on), S-01..S-03 were correct with both texts and no lookup, which does not contradict it.

## Separate defects worth their own tickets (not part of the fix above)

1. **`history` search** (cause 2). Fix this before trying any shorter tool text again: it turned a wrong first choice into wrong answers. It is fully testable without a model. It may not reduce the number of calls, and returning real transcript hits will add result tokens. `session_search` already does ranked transcript search, so check what can be reused.
2. **`source`** (cause 3): either return something useful or stop offering it for session references. Check provenance and the subagent authorisation of source references before changing recall results.
3. **`session_search` named in the `memory` tool** (cause 7).
4. **List-off corrected facts:** old and short both mostly answer with outdated values.

## Appendix: older short text (`093928Z` fresh questions, `124705Z` C and D)

Different tool text; not added to any table above. In `093928Z`, the "short" C and D rows actually sent the **old** text, so I left them out of the short side.

- `093928Z`, F: `history` after `recall` on 4 of 5 questions with older short, 1 of 5 with old. This was before the history rule was restored. In `163529Z`, current short did it on 2 of 5, old on 1 of 5.
- `124705Z`, C: lookups on 5/5 with old, 1/5 with older short.
- Older files than these were not used: I did not confirm their flags or which tool text reached resumed questions.

## How the numbers were made

- Source: `rows[].memory_tool_trace[]` in `results/completion-benchmark-guidance-*-completion-20261201T*.json`, and `lineage-B-*.json` in the list-on run folders.
- One added request = the calls sharing one `provider_call_index`; its input is `continuation_provider_usage`, its call output is `request_provider_usage.output_tokens`. Uncached = input minus cached.
- The `history` and `source` test ran the real provider methods on a temporary database with only the two tables they read (the full session database could not be created: the project `.venv` is broken, and the system Python lacks a package).
- Counting scripts are in `E:\AI_Project_Sem3\bench-tmp\lookup-analysis\` (`dump.py`, `count.py`, `repro.py`).
