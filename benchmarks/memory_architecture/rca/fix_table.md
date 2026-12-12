| Configuration | A1 | A3 | A4 | B1 | B2 | B3 | B4 | B5 | correct | wrong-abstain | gold reached (mean) | memory calls | tokens (k) | uncached input (k) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A original Hermes (rep 1) | ✓ | ✗ | ✓ | ✓ | ✗ | ✓ | ✓ | ✓ | 6/8 | 2 | 0.88 | 0 | 1079 | 305 |
| B as run in rep 1 (cloned path, invalid) | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✓ | 1/8 | 6 | 0.21 | 13 | 709 | 244 |
| B path fixed only (old plugin, same path) | ✗ | ✗ | ✗ | ✓ | ✗ | ✗ | ✗ | ✓ | 2/8 | 2 | 0.62 | 8 | 514 | – |
| C identity + FTS5 history | ✗ | ✗ | ✓ | ✓ | ✗ | ✓ | ✓ | ✓ | 5/8 | 1 | 0.75 | 12 | 663 | 165 |
| D C + paging, list, guidance | ✓ | ✗ | ✓ | ✓ | ✓ | ✗ | ✓ | ✓ | 6/8 | 2 | 1.00 | 17 | 797 | 179 |
| D2 D + per-term list hits | ✓ | ✗ | ✓ | ✓ | ✗ | ✗ | ✓ | ✓ | 5/8 | 2 | 0.88 | 15 | 738 | 213 |
| D3 D2 + read whole message (source slices) | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 7/8 | 1 | 1.00 | 21 | 863 | 195 |
| D4 D3 + earlier-conversation search note (checkpoint 2) | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 7/8 | 1 | 1.00 | 21 | 987 | 284 |
