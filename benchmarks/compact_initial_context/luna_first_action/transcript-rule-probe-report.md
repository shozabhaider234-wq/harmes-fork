# Transcript Rule Probe

**Run:** `luna-transcript-rule-2f2af6c10b7d` · gpt-6-luna · Codex Responses raw probe · 22 calls · 2 repeats per condition · 4,164 provider tokens. Full receipt: [luna-transcript-rule-2f2af6c10b7d.json](luna-transcript-rule-2f2af6c10b7d.json).

| Condition | Observed first action and answer | Result |
|---|---|---:|
| Prior scoped user fact, no snapshot header | Skip; 7318 correct | 2/2 |
| Same history with empty snapshot header | Skip/correct once; recall once | 1/2 skips |
| Assistant-only fact, no user source | Recall once; direct 7318 once | 1/2 recalls |
| Assistant confirms prior user fact | Skip; 7318 correct | 2/2 |
| User correction 7316 → 7318 | Skip; 7318 correct | 2/2 |
| Stale 7316 without update | Recall | 2/2 |
| Borealis-only or partial Atlas history | Atlas/port-scoped recall | 2/2 each |
| Arithmetic and Tokyo controls | Skip; correct answer | 2/2 each |

The empty snapshot header coincided with one extra recall in this small paired sample; the assistant-only result was inconsistent. These results suggest a prompt-placement effect worth checking, but this raw probe does not validate Hermes agent behavior. No production files were changed; confirm through the real agent path before applying any production guidance change.
