# Full memory test, 4 December 2026

Model `openai/gpt-6-luna` through Nous. Code: `memd/single-memd-tool` at `3d17b7a023`. 20 cases, 2 runs each, 4 setups
(160 turns, 1,427,613 tokens, no failed attempts). Synthetic facts, throwaway profiles.

- **Orig**: original Hermes (built-in memory).
- **Two**: memd, `memory` + `memd_memory` (default settings).
- **One-M**: memd, startup list, only `memory`.
- **One-D**: memd, startup list, only `memd_memory`.

## Per case: correct runs, tool calls per run, total tokens per run

| Case | Orig | Two | One-M | One-D |
|---|---|---|---|---|
| Recall: Orion region | 2/2, 0, 4,232 | 2/2, 0, 4,610 | 2/2, 0, 4,261 | 2/2, 0, 3,733 |
| Recall: Ember retries | 2/2, 0, 4,244 | 2/2, 0, 4,614 | 2/2, 0, 4,271 | 2/2, 0, 3,755 |
| Recall: Granite limit | 2/2, 0, 4,234 | 2/2, 0, 4,618 | 2/2, 0, 4,278 | 2/2, 0, 3,741 |
| Recall: Cobalt time | 2/2, 0, 4,236 | 2/2, 0, 4,618 | 2/2, 0, 4,268 | 2/2, 0, 3,744 |
| Recall: Delta source | 2/2, 0, 4,252 | 2/2, 0, 4,615 | 2/2, 0, 4,261 | 2/2, 0, 3,739 |
| Answer preference | 2/2, 0, 4,235 | 2/2, 0, 4,606 | 2/2, 0, 4,283 | 2/2, 0, 3,740 |
| General: 25 x 16 | 2/2, 0, 4,258 | 2/2, 1.5, 12,163 | 2/2, 1, 8,860 | 2/2, 0.5, 5,757 |
| Unknown fact | 2/2, 1.5, 11,997 | 2/2, 1, 9,904 | 2/2, 2.5, 17,656 | 2/2, 2, 12,561 |
| Event: "why did it fail" | 2/2, 0, 4,262 | 2/2, 0.5, 7,137 | 0/2, 4.5, 28,401 | 2/2, 1, 8,113 |
| Event: "what happened" | 2/2, 0.5, 6,525 | 2/2, 1, 9,457 | 0/2, 5, 31,681 | 2/2, 1, 8,177 |
| Event: "anything wrong" | 2/2, 2, 14,513 | 2/2, 1, 9,893 | 0/2, 3.5, 22,711 | 2/2, 2, 12,706 |
| Question before a change | 2/2, 0, 4,232 | 2/2, 0, 4,611 | 2/2, 0, 4,261 | 2/2, 0, 3,736 |
| Save a fact | 2/2, 1, 8,607 | 2/2, 1, 9,363 | 2/2, 1, 8,662 | 2/2, 1, 7,596 |
| Recall the saved fact | 2/2, 0, 4,246 | 2/2, 0, 4,624 | 2/2, 0, 4,273 | 2/2, 0, 3,749 |
| Correct a fact | 2/2, 1, 8,703 | 2/2, 1, 9,459 | 2/2, 1, 8,757 | 2/2, 1, 7,727 |
| Recall the correction | 2/2, 0, 4,355 | 2/2, 1.5, 12,608 | 2/2, 1, 9,315 | 2/2, 0, 3,776 |
| Resumed session after correction | 0/2, 3, 19,849 | 2/2, 3.5, 24,936 | 2/2, 0, 4,405 | 2/2, 0, 3,875 |
| Delete a fact | 2/2, 1, 8,650 | 2/2, 1, 9,406 | 2/2, 1, 8,704 | 2/2, 1, 7,662 |
| Ask after deletion | 2/2, 0, 4,269 | 2/2, 1.5, 12,499 | 2/2, 0, 4,287 | 2/2, 1.5, 10,464 |
| Find an earlier chat | 2/2, 3.5, 22,695 | 2/2, 5.5, 36,850 | 2/2, 4, 25,381 | 2/2, 5, 29,283 |

## Totals

| | Orig | Two | One-M | One-D |
|---|---|---|---|---|
| Correct (of 40) | 38 | 40 | 34 | 40 |
| Model calls | 67 | 80 | 89 | 72 |
| Tool calls | 27 | 40 | 49 | 32 |
| Total tokens | 305,195 | 401,187 | 425,957 | 295,274 |
| New input + output | 29,911 | 37,194 | 38,668 | 30,658 |
| Cached input | 275,284 | 363,993 | 387,289 | 264,616 |
| Turns with tool calls / their tokens | 13 / 190,242 | 22 / 318,073 | 17 / 327,279 | 19 / 216,337 |
| Turns without / their tokens | 27 / 114,953 | 18 / 83,114 | 23 / 98,678 | 21 / 78,937 |
| Tool result size (characters) | 36,781 | 45,136 | 61,986 | 35,065 |
| Approx. extra tokens per tool call | 5,000 | 5,400 | 5,200 | 4,500 |

Tool calls by name:

- Orig: tool_search 9, tool_describe 6, session_search 6, memory 6
- Two: memd_memory 21, tool_search 9, memory 6, tool_describe 2, session_search 2
- One-M: tool_search 16, tool_describe 10, session_search 17 (two calls held two searches), memory 6
- One-D: memd_memory 27, tool_search 3, tool_describe 1, session_search 1

"Extra tokens per tool call" is (total - 40 x that setup's no-tool turn average) / tool calls. It is an estimate:
session records give tokens per session, not per call.

## Notes

- Events were reset before each case, so no earlier chat held the answer. Original Hermes has no event records, so the
  event sat in its notes. The two-tool setup has no startup list, so records are in its prompt.
- Original Hermes failed the resumed-session case: it kept answering with the pre-correction value.
- 25 x 16 caused a `tool_search` in some memd runs and none in original Hermes. Cause not examined.
- memd `history` is still the old phrase-matching version on this branch.
- Not tested: compression, subagents, large or partial stores, other models, the interactive screen.
- Raw rows: `E:\AI_Project_Sem3\bench-tmp\full\turns.jsonl`. Scripts: session scratchpad `full.py`, `compare4.py`.
