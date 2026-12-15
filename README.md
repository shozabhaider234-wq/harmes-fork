# Mnemos Agent

**An open-source terminal agent with persistent memory, selective context formation and evidence-based procedural learning.**

Mnemos Agent is a fork of [Hermes Agent by Nous Research](https://github.com/NousResearch/hermes-agent). It keeps the Hermes agent loop and terminal experience, and adds a Rust memory service and an opt-in procedural learning system.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Research baseline: team-a-v1.0](https://img.shields.io/badge/research%20tag-team--a--v1.0-blue.svg)](https://github.com/shozabhaider234-wq/mnemos-agent/tree/team-a-v1.0)

**Mnemos Agent v1.0.1** supports Windows x64, Linux x64 and Linux ARM64. [Release downloads](https://github.com/shozabhaider234-wq/mnemos-agent/releases/tag/mnemos-v1.0.1) · [Installation](#installation)

## What is Mnemos Agent?

Mnemos runs a tool-using agent with your configured LLM provider. Its persistent store keeps structured facts, user preferences and episodic records across sessions. A small standing snapshot goes into startup context. Prefetch and explicit search bring additional material into context when relevant. The optimized profile also captures evidence from completed work and evaluates candidate procedures for future tasks.

## Why Mnemos?

- Keep preferences and constraints across sessions without spending prompt space on the entire store.
- Search structured semantic and episodic records and look up passages in prior conversations.
- Carry forward reusable guidance from successful work and user corrections.
- Let multiple agent processes serving the same profile share a memory daemon and embedding runtime.
- Use the familiar Hermes terminal interface, tools and provider configuration.

## Installation

The installer provisions an isolated Python environment. The platform archive includes the Rust daemon, INT8 MiniLM model and ONNX Runtime. You need Python 3.11 or newer and network access for Python dependencies.

### Windows PowerShell

Run from an empty download directory. The installer adds Mnemos to your user PATH. Use `-AddToUserPath:$false` for the current PowerShell session only.

```powershell
$release = 'https://github.com/shozabhaider234-wq/mnemos-agent/releases/download/mnemos-v1.0.1'
$bundle = 'mnemos-1.0.1-windows-x64.zip'
foreach ($file in @('install_mnemos.py', 'install_mnemos.ps1', "$bundle.sha256")) {
    Invoke-WebRequest -ErrorAction Stop -Uri "$release/$file" -OutFile $file
}
$sha = ((Get-Content -LiteralPath "$bundle.sha256" -Raw).Trim() -split '\s+')[0]
.\install_mnemos.ps1 -Archive "$release/$bundle" -Sha256 $sha -AddToUserPath
mnemos
```

### Linux

Run from an empty download directory with Python 3 and curl available.

```bash
install_mnemos() {
  local platform release bundle sha
  case "$(uname -m)" in
    x86_64) platform=x64 ;;
    aarch64|arm64) platform=arm64 ;;
    *) printf 'Unsupported Linux architecture\n' >&2; return 1 ;;
  esac
  release=https://github.com/shozabhaider234-wq/mnemos-agent/releases/download/mnemos-v1.0.1
  bundle="mnemos-1.0.1-linux-$platform.zip"
  curl -fsSLo install_mnemos.py "$release/install_mnemos.py" &&
  curl -fsSLo "$bundle.sha256" "$release/$bundle.sha256" &&
  sha="$(awk 'NR == 1 { print $1 }' "$bundle.sha256")" &&
  python3 ./install_mnemos.py --archive "$release/$bundle" --sha256 "$sha" &&
  export PATH="$HOME/.local/share/mnemos-app/bin:$PATH"
}
install_mnemos && mnemos
```

Add the PATH export to your shell startup file to use `mnemos` in new terminals. macOS is outside the v1.0.1 support matrix. Apple Silicon and Intel Mac support are planned for a future release.

### Manual ZIP installation

Download the platform ZIP, its companion `.zip.sha256` file and `install_mnemos.py` from the [release](https://github.com/shozabhaider234-wq/mnemos-agent/releases/tag/mnemos-v1.0.1). Inspect the installer before running it if you prefer. On Linux you can check the ZIP with `sha256sum -c <archive>.zip.sha256`. In PowerShell, use `Get-FileHash -Algorithm SHA256 <archive>.zip` and compare with the companion file. To install, use `python install_mnemos.py --archive <archive>.zip --sha256 <hash>`. On Windows, download the companion `install_mnemos.ps1` and use the Windows command above with the local ZIP path to configure PATH.

### Source build

Check out the tagged source with `git clone --branch mnemos-v1.0.1 https://github.com/shozabhaider234-wq/mnemos-agent.git`. Follow the [source build instructions](docs/research/mnemos-release-readiness.md#build-from-source) to compile memd, assemble the archive and install it. This path requires Rust and a platform C toolchain.

### Upgrade, rollback and uninstall

Run the installer with a new archive and SHA-256 to upgrade. Use `python install_mnemos.py --activate <previous-sha256>` to switch back to an installed version. The launcher changes after the new environment is built. Back up the profile before crossing a release that changes a database schema.

Close the terminal agent before running `python install_mnemos.py --uninstall`. Add `--purge-runtime` to remove managed Python downloads and dependency caches too. Use the same `--prefix` as the installation if you supplied one. These commands preserve profile data. Remove the Mnemos launcher directory from your user PATH if you added it.

## Quick start

Run `mnemos`. On first launch, follow the inherited setup wizard to configure a supported provider and model. The agent opens the existing terminal chat when credentials are ready. Future launches reuse the profile. Run `mnemos --help`, `mnemos --version`, or `mnemos memory setup` to verify and repair the installed memory configuration.

For a cross-session example, ask Mnemos to remember a preference such as using UTC in incident summaries. If the profile requires approval, approve the write. Exit, start a new conversation on the same profile and ask for an incident summary using your saved preferences.

If memory does not start, inspect `logs/memd.log` in the Mnemos profile and verify the platform archive checksum. Reinstall the release bundle if its runtime files are damaged. On Windows, check the Microsoft Visual C++ runtime if ONNX Runtime reports a missing DLL. For a setup or launch error, see [release readiness](docs/research/mnemos-release-readiness.md).

## Architecture

```mermaid
flowchart TD
  subgraph H["Inherited Hermes runtime"]
    CLI["Terminal CLI · mnemos"] --> Loop["Agent execution loop"]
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

- **Provider and profile.** Use `mnemos setup` for provider selection and credentials. Mnemos uses `%LOCALAPPDATA%/Mnemos` on Windows and `~/.mnemos` on Unix by default. Set `MNEMOS_HOME` to choose a separate data directory. The active Mnemos profile home contains `config.yaml`, `.env`, `auth.json` where applicable, and `state.db` for session storage. Keep experiments in a separate profile.
- **Memory.** Fresh profiles fill in the defaults from [optimized config.yaml](memd/optimized/config.yaml) and [optimized memd.json](memd/optimized/memd.json). The first file enables the provider, review and startup budgets. The second enables tiered storage, prefetch and storage budgets. Repeat setup preserves explicit profile settings.
- **Learning.** The optimized profile selects `learning.provider: prime` and enables trajectory learning. Set `learning.provider: none` to disable it. Fresh Mnemos profiles enable it automatically.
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

## Development and contributing

See [Contributing](CONTRIBUTING.md) for source setup and isolated test dependencies. Use the repository runner for Python tests and Cargo for the daemon:

```bash
python -m pm.build_env --source . --out .venv --group dev --group test
cargo build --manifest-path memd/Cargo.toml -p memd --release --locked
bash scripts/run_tests.sh memd/tests/
cargo test --manifest-path memd/Cargo.toml --workspace --no-default-features --locked
```

The no-default-features Rust suite avoids the ONNX runtime. See the [daemon README](memd/README.md) for model-backed tests and the [benchmark reproduction guide](docs/research/memory-architecture-benchmark.md#11-artifacts-and-reproduction) for experimental prerequisites and commands. Report issues and submit changes in the [Mnemos repository](https://github.com/shozabhaider234-wq/mnemos-agent). Include the revision, platform, reproduction steps and relevant test results.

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
