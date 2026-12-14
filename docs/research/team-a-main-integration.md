# Team A: integration into `main`

Integration of the final decoupled memory architecture into `main`. No architecture change or benchmark tuning was
made here; the changes added during integration are listed in section 4.

## 1. Manifest

| Item | Value |
|---|---|
| Base | `origin/main` `9f3d2ac840` (local `main` was `4101bb0a83`, 10 commits behind, 0 ahead) |
| Merged branch | `memd/decoupled-storage` at `a00e4d7e0b` (73 commits), `--no-ff`, no conflicts |
| Integration branch | `integration/team-a-final` |
| Rollback tags | `backup/main-local-pre-team-a`, `backup/main-origin-pre-team-a` |
| Checkpoints kept | `baseline-hermes`, `memory-retrieval-fixes-checkpoint-1/2`, `team-a-frozen-a59ebfd243`, `decoupled-storage-base`, `team-a-final-decoupled`, `final-benchmark-frozen` |

`f42f579cf8`, `a59ebfd243` and `924a7b199c` are all ancestors of `a00e4d7e0b`, so merging that one branch brings the
whole architecture and the completed benchmark. No cherry-pick was needed. The full commit list is
`git log origin/main..a00e4d7e0b`.

### Branches not merged

| Branch | Why |
|---|---|
| `ci/standard-runners`, `memd/gate-tool-orders` | Their two commits are already in `origin/main` |
| `codex/b2-memory-subagent`, `memd/fix-history-search` | No patch-unique commits; already in the final branch |
| `origin/b1/week1-setup` | Two docs/interface commits by another team member; not Team A work |
| `origin/b2/week1-contract-and-mock-scorer` | One decision-log commit by another team member |

`adding_skills_as_an_artifact` does not exist locally or on `origin`. Nothing from Team B's work was merged, and no
branch was modified or deleted.

## 2. What was verified

| Area | Evidence |
|---|---|
| Shared Rust daemon, NDJSON protocol, SQLite, concurrency | Rust tests; smoke: one daemon, two agents on the same process |
| Profile identity and isolation | memd profile tests; ordinary profile started no daemon |
| Decoupled standing and retrievable tiers, overflow | memd tests; smoke: overflow fact retrieved in a new session, standing rule followed |
| Compact startup snapshot | Smoke: 282 tokens; the stored snapshot holds the standing rule and not the plain fact |
| Lean background review and durable queue | Smoke: no tool schemas sent, 3 jobs completed, correction applied |
| Ranked history search (FTS5) | Smoke: `memd_memory` `history` call. The `memd/fix-history-search` change is in the final branch |
| Procedural learning (Prime) | Smoke: evaluation ran with one learning call |

The feature "correction and conflict policies" has one open test failure; see section 6.

## 3. Missing feature found and fixed

The shipped optimized configuration (`memd/optimized/config.yaml`) did **not** enable procedural learning, although
the benchmarked Team A arm did (`CONFIG_B` in `benchmarks/complete_architecture/common.py`). It now does, and a test
asserts that the shipped `learning` block equals the benchmarked one.

## 4. Changes made during integration

| File | Change |
|---|---|
| `memd/optimized/config.yaml` | Learning block; explicit `memory_char_limit`, `user_char_limit`, snapshot `token_budget` |
| `memd/optimized/memd.json` | Explicit `episodic_char_limit` |
| `memd/tests/test_optimized_config.py` | Asserts the explicit values and the learning block |
| `agent/background_review.py` | `_selective_review` checks use `is True`, so a `MagicMock` agent no longer gets the addendum. Real agents hold a `bool`, so their behaviour is unchanged |
| `tests/agent/test_core_profile_benchmark.py` | Expected actions include `list`, which the branch added |
| `tests/agent/test_model_recall_dataset.py` | Expected categories include `general_knowledge_control`, which the branch added |
| Nine files under `benchmarks/` | Lint: explicit encodings and one f-string. `ruff` went from 12 errors to 0 |
| `README.md`, `TEAM_A_README.md`, this file | Documentation |

## 5. Final configuration (`memd/optimized/`)

| Setting | Value |
|---|---|
| Decoupled storage | on |
| Total semantic / user storage | 200,000 / 100,000 characters |
| Standing semantic / user | 2,200 / 1,375 characters |
| Episodic | 100,000 characters |
| Startup snapshot | 1,500 tokens |
| Review | lean, one call; capacity-loop guard |
| Search guidance | question-only note |
| Learning | Prime trajectory evaluation with its pre-gate |
| Embeddings | INT8 MiniLM, installed by hand with `hermes memd reembed` |

Profiles that do not select this configuration keep the original Hermes defaults. Strict unrequested-write
suppression, the broad review selector, cross-session review batching and unvalidated ranking changes are not enabled.

## 6. Test results

Windows 11, Python 3.14. `main` means `origin/main` in its own worktree and environment.

| Check | Result |
|---|---|
| Rust tests | 39 passed, 2 ignored (ONNX) |
| `ruff check .` | clean |
| Windows footgun check | clean, 1,867 files |
| Python: `memd/tests` and 360 files importing changed modules | first run 3,866 passed, 81 failed (most memd failures: daemon not built in the new worktree) |
| Re-run of the 48 failing or uncollected files | 1,246 passed, 60 failed |
| Same files that exist on `main` (35) | 1,114 passed, 58 failed |

The whole suite (about 28,600 tests) was not run: it was too slow on this machine.

Nine tests failed on the integration tree and not in the `main` run:

| Test | Explanation |
|---|---|
| `test_authorization_gate`, `test_background_review`, `test_sequential_tool_interrupt` | Timing under load; pass when run serially |
| `test_delegate_capacity_interrupt` | Flaky; also failed 3 of 3 serial runs on `main` |
| `test_inline_edit_persistence[replace-concurrent]` | Flaky; other parameters of the same test fail on `main` |
| `test_refine_focus` | Fixed (section 4) |
| `test_core_profile_benchmark`, `test_model_recall_dataset` | Stale expectations in Team A tests; fixed |
| `memd/tests/test_write_checks.py::test_repeat_correction_conflict_and_event_are_told_apart` | **Still failing.** A reworded repeat ("primary" for "main") is stored again instead of being reported as already stored |

The write-check failure is in code identical to the benchmarked `a00e4d7e0b` and was known from the earlier
reliability validation. It means near-duplicate entries can accumulate; the smoke test saw one such pair. It is
recorded as a limitation, not fixed, so that the merged behaviour is the benchmarked behaviour.

The other failures also occur on `main` (turn leases, liveness watchdog, subdirectory hints, relay metrics,
logging, config and plugin command tests). Six memd client and bridge tests fail on `main` and pass here. Two test
files collect no tests on either tree.

## 7. Smoke test

Real `openai-codex` / `gpt-6-luna`, the shipped optimized configuration, INT8 embeddings, a disposable
`HERMES_HOME`. The 468-objective benchmark was not rerun.

Seeding, one shared daemon, new memory stored, correction applied, configuration loaded, startup snapshot, lean
review without tool schemas, `memd_memory` offered, overflow retrieval in a new session, persistence across
processes, history search, learning evaluated, token capture, two agents sharing the daemon, and no silent native
fallback all behaved as intended. An ordinary profile without the optimized settings used native memory files with no
daemon. The first script's two failures were errors in the script's expectations and were rechecked.

Limits of this run:

- The 64-bit release daemon could not be rebuilt here (no 64-bit linker). The smoke test used the benchmark build;
  `memd/crates` is identical between `a00e4d7e0b` and the integration tree. Rust tests were built for 32-bit GNU.
- The smoke test ran before the one-line `_selective_review` change.

## 8. Benchmark results (unchanged from the sealed run)

| Measure | Original Hermes | Team A |
|---|---|---|
| Objectives passed | 137/234 (58.5%) | 180/234 (76.9%) |
| Scored tokens | 55.95M | 54.65M |
| Tokens per success | 408k | 304k |
| Incorrect abstentions | 38 | 14 |

No RAM reduction was demonstrated. Absolute token savings are not established once interrupted runs are counted.
The group-level difference is not significant at p < 0.05. These are synthetic evaluations, not official leaderboard
scores. See `docs/research/memory-architecture-benchmark.md`.

## 9. Open items and limitations

- The reworded-repeat failure above.
- `hermes memory setup` does not keep `decoupled_storage`, `semantic_storage_chars`, `user_storage_chars` or
  `search_note_asks_only`; merge the optimized keys again after running it.
- Committed benchmark results (part of `a00e4d7e0b`) contain local Windows user paths and `learning.db` files. No
  credentials or auth files were found. Decide whether that is acceptable **before pushing**.

## 10. Rollback

```bash
git reset --hard backup/main-local-pre-team-a    # local main as it was
git reset --hard backup/main-origin-pre-team-a   # origin/main as it was
```

To turn the architecture off for one profile, remove the optimized keys from its `config.yaml` and `memd.json`.

## 11. Working tree

The original checkout stays on `memd/decoupled-storage`. Its uncommitted change to
`website/docs/user-guide/features/skills.md` and its untracked `bench/` directory were not touched. Nothing was
pushed.
