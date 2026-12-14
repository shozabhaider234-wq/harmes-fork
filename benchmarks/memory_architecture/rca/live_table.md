| Configuration | A1 | A3 | A4 | B1 | B2 | B3 | B4 | B5 | correct | tokens (k) |
|---|---|---|---|---|---|---|---|---|---|---|
| A original Hermes (rep 1, as run) | ✓ (1.00) | ✗ | ✓ (0.50) | ✓ (1.00) | ✗ (0.75) | ✓ (1.00) | ✓ (1.00) | ✓ | 6/8 | 1079 |
| B as run in rep 1 (profile cloned) | ✗ (0.25) | ✗ | ✗ (0.00) | ✗ (0.00) | ✗ (1.00) | ✗ (0.00) | ✗ (0.00) | ✓ | 1/8 | 709 |
| B, same path (only the harness defect removed) | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✗ (1.00) | ✓ | 2/8 | 514 |
| B, same path + Hermes FTS5 history | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✓ (1.00) | ✓ | 3/8 | 612 |
| B, same path + FTS5 history, live session excluded after a 20-row scan (flawed: live-session rows fill the scan) | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✓ (1.00) | ✓ | 3/8 | 618 |
| B, same path + FTS5 history, live session excluded after a 100-row scan | ✗ (1.00) | ✗ | ✗ (0.00) | ✓ (1.00) | ✗ (0.25) | ✗ (0.50) | ✓ (1.00) | ✓ | 3/8 | 581 |

Cell = pass/fail (fraction of gold tokens that reached the main model; blank = no gold tokens).
