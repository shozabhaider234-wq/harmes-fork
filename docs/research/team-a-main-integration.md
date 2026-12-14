# Team A: integration and release report

**Status (2026-12-14): not ready to publish as-is.** The code is verified; the unpublished history contains the local
Windows user name and `origin` is a public repository. See section 8 for the decision needed. Nothing has been pushed. An empty untracked file named `2` appeared there during release checks; its origin is unknown and it was left in place.

| Item | Value |
|---|---|
| Merge commit and release tag | `1c8bcda366`, `team-a-v1.0` |
| `main` | the tag, plus one commit that updates only this report |
| Daemon | 64-bit, built from that source; SHA-256 `a684a34b943f7b8f14e2b202152f9d20010e6a6f83bae37840f12821e257a94f` |
| Smoke test | 22 of 23 checks passed; the one failure was an error in the check (section 7) |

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

`adding_skills_as_an_artifact` was not found: not in local or remote-tracking refs, the 16 heads on `origin`, stashes,
reflogs, commit messages, tracked files (other than this report) or the neighbouring `hermes-baseline` clone. It may
exist only in another person's clone or fork. AVO is not implemented on `main` (`docs/PRIME_LEARNING.md`), no AVO
provider is registered, and nothing from Team B's work was merged. No branch was modified or deleted.

## 2. What was verified

| Area | Evidence |
|---|---|
| Shared Rust daemon, NDJSON protocol, SQLite, concurrency | Rust tests; smoke: one daemon, two agents on the same process |
| Profile identity and isolation | memd profile tests; ordinary profile started no daemon |
| Decoupled standing and retrievable tiers, overflow | memd tests; smoke: overflow fact retrieved in a new session, standing rule followed |
| Compact startup snapshot | Smoke: 297 tokens; the stored snapshot holds the standing rule and not the plain fact |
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

Windows 11, Python 3.14. `main` in this section means `origin/main`, in its own worktree and environment.

| Check | Result |
|---|---|
| Rust tests, 64-bit, from the merged source, ignored tests included | 41 passed, 0 failed, 0 ignored |
| `ruff check .` | clean |
| Windows footgun check | clean, 1,867 files |
| Python: `memd/tests` and 360 files importing changed modules | first run 3,866 passed, 81 failed (most memd failures: daemon not built in the new worktree) |
| Re-run of the 48 failing or uncollected files | 1,246 passed, 60 failed |
| Same files that exist on `main` (35) | 1,114 passed, 58 failed |

### Failures by kind

| Kind | What | State |
|---|---|---|
| Pre-existing | 52 test names that fail on both trees (turn leases, liveness watchdog, subdirectory hints, relay metrics, logging, config and plugin command tests, among others). Root causes were not investigated | open, not from Team A |
| Environment | daemon not built in a new worktree (first run; six memd tests in the `main` run); MiniLM model directory absent (one Rust test, passes with `MEMD_MODEL_DIR` set); two files that collect no tests on either tree | resolved for memd and Rust |
| Timing | `test_authorization_gate`, `test_background_review`, `test_sequential_tool_interrupt` pass serially; `test_delegate_capacity_interrupt` and `test_inline_edit_persistence` are flaky on `main` too | open |
| Integration regression | `test_refine_focus`: a mock agent received the review addendum | fixed (section 4) |
| Stale Team A tests | `test_core_profile_benchmark`, `test_model_recall_dataset` | fixed |
| Team A limitation | `memd/tests/test_write_checks.py::test_repeat_correction_conflict_and_event_are_told_apart` | **still failing** |

**Semantic duplicates (known limitation).** A reworded repeat ("primary" for "main") is stored again instead of being
reported as already stored. Both smoke runs also produced a pair: a plain "leaves on Fridays" entry and a second entry
that repeats it with the pager tool name. The code is that of the benchmarked build. Reconciliation was not redesigned.

### Not tested

The whole suite (about 28,600 tests; too slow on this machine), an MSVC build, Linux and macOS, model providers other
than `openai-codex`, the gateway and desktop surfaces end to end, and long-running or large-store use. The Python run
was not repeated in full after the last fixes; the affected files were.

## 7. Daemon build and smoke test

**Build.** No MSVC build tools are installed. The repository's own GNU toolchain was used: rustc 1.100.0
`x86_64-pc-windows-gnu` (`memd/.rustup-test`) with MinGW-w64 GCC (`memd/msys2`), through
`memd/scripts/windows.ps1 -Action build -Release`. The result is a PE x86-64 executable that imports only Windows
system DLLs. It is not byte-identical to the benchmark binary and is not committed.

**Smoke test.** Real Hermes, `openai-codex` / `gpt-6-luna`, the shipped optimized configuration, INT8 embeddings, the
freshly built daemon, disposable profiles. Run after all integration changes.

| Verified | Evidence |
|---|---|
| Decoupled standing and retrievable tiers | 26 facts: 1 standing rule, 25 retrievable; the snapshot (297 tokens) holds the rule only |
| Retrieval and persistence across sessions | retrievable fact answered in a new process |
| Correction | release day changed from Monday to Friday |
| FTS5 history search | `memd_memory` `history` call answered with the session |
| Lean review | no tool schemas sent; 3 review jobs completed |
| Unified tool | `memd_memory` offered, no native `memory` tool beside it |
| Procedural learning | enabled; one learning call, jobs ended `empty` (nothing worth a procedure) |
| Shared daemon | two concurrent agents, one process |
| Stable identity | after renaming the profile directory, the profile ID and all 27 records' namespace were unchanged and recall worked |
| No native fallback | no `MEMORY.md`, no memory provider errors in the logs |
| Ordinary profile | native memory files, no daemon, no `memd_memory` (3 of 3) |

The failing check compared the whole `identity.json`; its `last_home` field is meant to change when a profile moves.
The corrected comparison was confirmed from the files the run left, not by running it again. Copied credentials were
removed afterwards.

## 8. Privacy audit

Scope: every object that pushing `main` and `team-a-v1.0` would add (4,469 files, 213 MB, in the 62 commits not yet on
any remote branch), scanned with a pattern script and TruffleHog (no online verification).

| Looked for | Found |
|---|---|
| API keys, tokens, JWTs, private keys, auth files | none (one TruffleHog hit is a random hex ID in a list of IDs) |
| Email addresses in file contents | placeholders only |
| Model binaries | none |
| Windows user name, mostly in absolute paths | **1,865 files**: benchmark JSON and logs (tracebacks, temp and Python paths), 10 `learning.db`, a few reports and scripts |
| Project drive paths (`E:\AI_Project...`) | 872 files; project folder names only |
| SQLite databases | 40 `learning.db`, 16 review queues; synthetic benchmark tasks |
| Temporary files | one `learning.db-shm` |

Already public: a few files containing the user name are on `origin/main` and `origin/memd/single-memd-tool`, and 14 of
the merge's commits are already on a remote branch. Commit author name and email are those of the published commits.

### Proposed cleanup (needs approval; not run on this repository)

Rewrite only the commits that are on no remote, replacing the user name with `bench`. Both are five characters, so
file sizes, SQLite records and every measurement stay the same. No published commit changes and no force-push is needed.

Rehearsed on a throwaway clone: 1,867 files differ, lines added equal lines removed (15,804), the only remaining
occurrences are in two files already public on `origin/main`, and the tag stays annotated. In memory, all 997 JSON
files that changed parse to the same values apart from the name, and the databases pass `integrity_check` with the same
rows. No committed file pins the SHA-256 of a changed file.

```powershell
cd E:\AI_Project_Sem3\harmes-fork
git tag backup/main-pre-sanitize main
git tag backup/team-a-v1.0-unsanitized "team-a-v1.0^{}"
$published = git for-each-ref --format='%(objectname)' refs/remotes | Sort-Object -Unique
python E:\AI_Project_Sem3\bench-tmp\release-prep\rewrite.py . $published
git diff --shortstat backup/main-pre-sanitize main
```

`main` must not be checked out in any worktree while this runs. Commit hashes after the published ones will change,
including those quoted in this report and in the benchmark documents; the originals stay reachable locally through the
existing tags. Do not push those tags or `memd/decoupled-storage`, which keep the old contents.

## 9. Publishing

After the decision above, and only with authorization:

```powershell
git push --atomic origin refs/heads/main:refs/heads/main refs/tags/team-a-v1.0
```

Never use `--tags`, `--all` or `--mirror` here. The same command applies if the user name is judged acceptable and no
rewrite is done.

## 10. Benchmark results (unchanged from the sealed run)

| Measure | Original Hermes | Team A |
|---|---|---|
| Objectives passed | 137/234 (58.5%) | 180/234 (76.9%) |
| Scored tokens | 55.95M | 54.65M |
| Tokens per success | 408k | 304k |
| Incorrect abstentions | 38 | 14 |

No RAM reduction was demonstrated. Absolute token savings are not established once interrupted runs are counted.
The group-level difference is not significant at p < 0.05. These are synthetic evaluations, not official leaderboard
scores. See `docs/research/memory-architecture-benchmark.md`.

## 11. Known limitations

- Semantic duplicates, above.
- `hermes memory setup` does not keep `decoupled_storage`, `semantic_storage_chars`, `user_storage_chars` or
  `search_note_asks_only`; merge the optimized keys again after running it.
- INT8 embeddings are a manual install step.

## 12. Rollback

```bash
git reset --hard backup/main-local-pre-team-a    # local main as it was
git reset --hard backup/main-origin-pre-team-a   # origin/main as it was
```

To turn the architecture off for one profile, remove the optimized keys from its `config.yaml` and `memd.json`.

## 13. Working tree

The original checkout stays on `memd/decoupled-storage`. Its uncommitted change to
`website/docs/user-guide/features/skills.md` and its untracked `bench/` directory were not touched. Nothing was
pushed. An empty untracked file named `2` appeared there during release checks; its origin is unknown and it was left in place.
