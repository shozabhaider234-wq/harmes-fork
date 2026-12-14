# Mnemos Agent

**An open-source terminal agent with persistent memory, selective context formation and evidence-based procedural learning.**

Mnemos Agent is a fork of [Hermes Agent by Nous Research](https://github.com/NousResearch/hermes-agent). It keeps the Hermes agent loop and terminal experience, and adds a Rust memory service and an opt-in procedural learning system.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Research baseline: team-a-v1.0](https://img.shields.io/badge/research%20tag-team--a--v1.0-blue.svg)](https://github.com/shozabhaider234-wq/harmes-fork/tree/team-a-v1.0)

**Installation status.** Public Mnemos installers and the `mnemos` command are pending. The [source workflow](#installation) uses the inherited `hermes` command.

## What is Mnemos Agent?

Mnemos runs a tool-using agent with your configured LLM provider. Its persistent store keeps structured facts, user preferences and episodic records across sessions. A small standing snapshot goes into startup context. Prefetch and explicit search bring additional material into context when relevant. The optimized profile also captures evidence from completed work and evaluates candidate procedures for future tasks.

## Why Mnemos?

- Keep preferences and constraints across sessions without spending prompt space on the entire store.
- Search structured semantic and episodic records and look up passages in prior conversations.
- Carry forward reusable guidance from successful work and user corrections.
- Let multiple agent processes serving the same profile share a memory daemon and embedding runtime.
- Use the familiar Hermes terminal interface, tools and provider configuration.

## Installation

| Path | Status |
|---|---|
| Linux | Public installer, upgrade and uninstall pending |
| macOS | Public installer, upgrade and uninstall pending |
| Windows PowerShell | Public installer, upgrade and uninstall pending. The benchmark used Windows 11. |
| Source | Developer setup available through the inherited Hermes tooling |

For a source checkout, install Git and a Python version supported by [the package manifest](pyproject.toml) (3.11–3.14). Building the memory daemon also needs Rust/Cargo and a compatible C compiler and linker for bundled SQLite and sqlite-vec. Local embeddings require the model files and a compatible ONNX Runtime library. See the [daemon build and model instructions](memd/README.md).

```bash
git clone --branch main https://github.com/shozabhaider234-wq/harmes-fork.git
cd harmes-fork
source ./activate
```

PowerShell uses `. .\activate.ps1` from the checkout. Follow the [source configuration walkthrough](TEAM_A_README.md#6-running-the-optimized-architecture) to provision the daemon and apply the optimized settings. Keep profile data separate from the checkout. For source upgrades, review changes to the profile settings and back up the profile before updating the checkout and rebuilding the daemon. To remove a source installation, deactivate the development shell and remove the checkout when no longer needed. Profile data and credentials live separately and need their own retention or deletion decision. [Distribution requirements](docs/mnemos-distribution.md) track the pending public paths.

## Quick start

From the activated source checkout:

```bash
hermes setup
hermes --help
```

Use `hermes setup` to select and authenticate a provider. Follow the source walkthrough to install the local plugin first. In memory setup, select `hermes-memd`, then apply the two optimized configuration files linked below. Run `hermes` to start chat. The intended public entry point, `mnemos`, will launch the interactive terminal once distribution ships.

To try cross-session memory with the configured source build, ask the agent to remember that you prefer UTC in incident summaries. Approve the write if prompted and check that it was saved. Exit, start a new conversation on the same profile, and ask the agent to draft an incident summary using your saved preferences.

## Architecture

```mermaid
flowchart TD
  subgraph H["Inherited Hermes runtime"]
    CLI["Terminal CLI · hermes today · mnemos planned"] --> Loop["Agent execution loop"]
    Loop <--> LLM["Configured LLM provider"]
    Sessions["SQLite session transcripts"]
    Loop --> Sessions
  end
  subgraph M["Mnemos extensions"]
    Prefetch["Memory prefetch"] --> Context["Context builder · compact startup and retrieved context"]
    Tool["Unified memory tool · memd_memory"] --> Context
    Daemon["Shared Rust memory daemon"] --> Hybrid["Hybrid vector and keyword retrieval"]
    Hybrid <--> Store["SQLite · standing, retrievable and episodic records"]
    Review["Lean background memory evaluator"] --> Daemon
    Tool --> History["Historical transcript search · FTS5"]
    History --> Context
    Proc["Procedural learning engine"] <--> Procedures["SQLite procedure store"]
    Proc --> Context
    Prefetch --> Daemon
    Tool --> Daemon
    Daemon --> Context
  end
  Loop --> Prefetch
  Loop --> Tool
  Loop --> Review
  Loop --> Proc
  Review <--> LLM
  Proc <--> LLM
  History --> Sessions
  Sessions --> Proc
  Context --> Loop
```

The daemon serves local IPC and generates embeddings locally. The Python integration builds context, searches Hermes's session database, and schedules background work. The lean evaluator sends selected new messages and candidate memories for a single reconciliation call, then checks proposed changes before writing.

## Memory architecture

| Memory component | Default optimized budget |
|---|---:|
| Standing semantic memory | 2,200 characters |
| Total semantic memory | 200,000 characters |
| Standing user memory | 1,375 characters |
| Total user memory | 100,000 characters |
| Episodic memory | 100,000 characters |
| Startup memory snapshot | 1,500 tokens |

**Standing semantic memory** contains durable facts and constraints. **Standing user memory** holds durable profile details and preferences. Standing entries are eligible for startup context. **Retrievable semantic memory** and **retrievable user memory** retain additional records, including overflow from their standing budgets, for retrieval when needed. Their total storage limits include standing entries. **Episodic memory** stores records of events or outcomes under a separate limit. **Historical transcripts** remain in the Hermes session database and can be searched for original passages. **Procedural knowledge** is versioned guidance in a separate learning database.

Storage limits govern retained content in characters. The startup token budget separately governs how much of the standing store can enter initial context. The single unified memory tool replaces the wider memory surface when the startup snapshot is complete and the optimized option is enabled. [Technical architecture](TEAM_A_README.md)

## Continual learning

The Prime-inspired learning provider records evidence from prior trajectories, including outcomes and user corrections, with references to the underlying sessions. A background evaluator can propose new guidance, revisions or no change. Evidence and validation rules determine which procedures become active. Relevant active procedures can be retrieved under a token budget for future turns. Learning changes external procedural memory while the provider's model weights stay fixed. [Procedural learning design](docs/research/trajectory-learning.md)

## Benchmarks

The final comprehensive evaluation used `gpt-6-luna` via `openai-codex` on Windows 11, with **468 scored executions across three repetitions**. It compared Original Hermes at `f42f579cf8bac4918ac9599bece71618afadd846` with the final decoupled architecture at `ca37c98bcd9b8a8a5b4ad41f27ea02c0a11c4ddd` (recorded during the run as `924a7b199c`). The synthetic tasks drew on benchmark designs previously used in development, with fresh seeds. These results are a project evaluation outside official benchmark leaderboards. [Commit mapping](docs/research/commit-hash-mapping.md)

| Metric | Original Hermes | Mnemos Agent | Observed change |
|---|---:|---:|---:|
| Correct objectives | 137/234 | 180/234 | +43 |
| Overall accuracy | 58.5% | 76.9% | +18.4 pp |
| First-attempt accuracy | 55.1% | 73.5% | +18.4 pp |
| Total scored tokens | 55.95M | 54.65M | −2.3% |
| Tokens per successful task | 408k | 304k | −25.7% |
| Incorrect abstentions | 38 | 14 | −63.2% |
| Continual workflow objectives | 58/72 | 64/72 | +6 |
| Test-time learning | 8/18 | 8/18 | No change |

The grouped sign-flip test over 16 task groups gave **p = 0.097**. Including interrupted-run expenditure changes the absolute token comparison to approximately **+2.2%** for Mnemos. The tokens-per-success change uses the unrounded counts.

| RAM configuration (peak aggregate RSS) | Original Hermes | Mnemos Agent |
|---|---:|---:|
| 20 agents, separate profiles | 5,389 MB | 6,717 MB |
| 20 agents, shared profile | 5,411 MB | 5,440 MB |
| Completed agents in each configuration | 20/20 | 20/20 |

Overall RAM was higher with separate profiles and close with a shared profile. This was one question per topology after serial credential warm-up. Exhaustive aggregation and test-time learning remain limitations.

[Full report](docs/research/memory-architecture-benchmark.md) · [Raw execution results](benchmarks/memory_architecture/results/) · [Scored objectives](benchmarks/memory_architecture/results/final-analysis/units.csv) · [Original RAM data](benchmarks/memory_architecture/results/final-ram.json) · [Deduplicated Mnemos RAM data](benchmarks/memory_architecture/results/final-ram-b-dedup.json) · [Reproduction instructions](docs/research/memory-architecture-benchmark.md#11-artifacts-and-reproduction)

## Supported capabilities

| Inherited from Hermes | Added by Mnemos |
|---|---|
| Interactive terminal chat and model/provider selection | Shared local Rust daemon and hybrid structured memory retrieval |
| Terminal commands, file tools and browser tools, subject to enabled toolsets and prerequisites | Standing and retrievable tiers, compact startup context and selective prefetch |
| Skills, subagent delegation and scheduled jobs | Lean background memory review, unified memory access and transcript lookup |
| Local profiles and persistent session history | Evidence-based procedural learning and retrieval |

## Configuration

- **Provider and profile.** Use `hermes setup` for provider selection and credentials. The active Hermes profile home contains `config.yaml`, `.env`, `auth.json` where applicable, and `state.db` for session storage. Keep experiments in a separate profile.
- **Memory.** Merge [optimized config.yaml](memd/optimized/config.yaml) into the profile configuration and apply [optimized memd.json](memd/optimized/memd.json) in that profile home. The first file enables the provider, review and startup budgets. The second enables tiered storage, prefetch and storage budgets. Review setup changes before reapplying your settings.
- **Learning.** The optimized profile selects `learning.provider: prime` and enables trajectory learning. Set `learning.provider: none` to disable it. The source defaults leave the Mnemos memory and learning providers opt-in. Task 2 will establish and verify the installer defaults.
- **Stored data.** The daemon stores records below the profile's `memd/` directory, with `model.json` selecting the active store if present. Learning uses `learning/learning.db` and memory review has its own durable queue. Use an explicit forget request or the unified memory tool's `remove` action for individual records. Transcript and procedure retention are separate from structured memory.

## Privacy and security

Structured memories, transcripts, procedure records and pending reviews can contain personal or work information. Credentials may be saved in the profile's `.env` or OAuth store. Protect the profile directory and its backups with filesystem permissions.

When using a remote provider, messages, selected memories, transcript excerpts and procedures may be sent as context. Background memory and learning calls may also send conversation evidence to the configured model endpoint. Local embedding inference and SQLite storage are separate from those calls.

Local IPC and profile scoping provide a sharing boundary for agents, with a current-user named pipe on Windows. Treat processes with access to the same profile as trusted peers. The memory stack does not provide an encrypted vault or a security boundary between those peers. Review what gets stored and remove sensitive records and any corresponding transcripts, procedures or backups separately.

## Known limitations

- Semantic paraphrases can produce duplicate records, and text cues can misclassify standing facts.
- Exhaustive historical aggregation remains difficult. Retrieval latency increases with store size.
- The comprehensive benchmark found no overall RAM reduction or test-time learning gain.
- Validation covers a limited set of platforms and toolchains. The benchmark report records a pre-existing memory test failure and provider credential warm-up requirements.
- Source setup still needs manual optimized configuration and an explicit INT8 model step. The default memory setup can replace optimized storage settings.

## Development and contributing

See [Contributing](CONTRIBUTING.md) for source setup and isolated test dependencies. Use the repository runner for Python tests and Cargo for the daemon:

```bash
python -m pm.build_env --source . --out .venv --group dev --group test
cargo build --manifest-path memd/Cargo.toml -p memd --release --locked
bash scripts/run_tests.sh memd/tests/
cargo test --manifest-path memd/Cargo.toml --workspace --no-default-features --locked
```

The no-default-features Rust suite avoids the ONNX runtime. See the [daemon README](memd/README.md) for model-backed tests and the [benchmark reproduction guide](docs/research/memory-architecture-benchmark.md#11-artifacts-and-reproduction) for experimental prerequisites and commands. Report issues and submit changes in the [Mnemos repository](https://github.com/shozabhaider234-wq/harmes-fork). Include the revision, platform, reproduction steps and relevant test results.

## Roadmap

- Reduce memory overhead in separate-profile deployments.
- Improve historical reasoning and exhaustive aggregation.
- Strengthen procedure evaluation and retrieval.
- Improve semantic deduplication.
- Ship and test cross-platform packaging.
- Explore optional alternative learning providers.

## License and acknowledgements

Mnemos Agent is built on **Hermes Agent by Nous Research**, released under the MIT License. We gratefully acknowledge the Hermes contributors. Mnemos also draws on jcode's memory design and Prime Intellect's continual harness, and uses MiniLM embeddings, ONNX Runtime and SQLite. RLM research informs the context-access design. Mnemos uses selective retrieval, compact context packages and progressive memory access rather than the full recursive execution strategy.

[Hermes Agent](https://github.com/NousResearch/hermes-agent) · [License](LICENSE) · [Third-party notices and research credits](THIRD_PARTY_NOTICES.md)
