# Hermes versus memd benchmark

This directory isolates benchmark artifacts from existing benchmark work. It uses a deterministic synthetic dataset and never reads or writes a production Hermes profile or memory database.

## Implementations pinned for this comparison

- **A, upstream Hermes:** `E:\AI_Project_Sem3\hermes-baseline`, genuine `NousResearch/hermes-agent` commit `f42f579cf8bac4918ac9599bece71618afadd846`.
- **B, Harmes + memd:** this checkout at source HEAD `76f29c4bfe8e8fd17e832a074afd1578ad0fcdd3`; the working tree already had uncommitted changes at benchmark start. Do not reset or clean it.
- **C, fork without memd:** optional ablation, only after confirming a supported Hermes memory provider/profile setup that disables the plugin. It is not a substitute for A.
- Provider/model are fixed to `openai-codex` / `gpt-6-luna`. The pilot forces read-only Codex credential resolution and stops unless the resulting usage receipt reports the requested provider/model. Never put OAuth material in this directory. On this host, Hermes supports the existing Codex auth store as a read-only fallback for profile homes beneath `%LOCALAPPDATA%\hermes\profiles`; the pilot creates unique profile homes there and copies no credentials.

## Dataset

Generate the common 10,000-record dataset and answer-key queries:

```powershell
python .\benchmarks\hermes_vs_memd\run_benchmark.py --prepare-dataset
```

The 100- and 1,000-record datasets are exact prefixes. Records contain only deterministic synthetic facts. `dataset/questions.jsonl` includes exact-answer questions with relevant record IDs.

## Token-free memd pilot

The runner's pilot path validates the real Rust daemon, Python named-pipe client, embedding model, and isolated SQLite database. It does not call Hermes or an LLM and is not an A/B result. Supply a compatible existing ONNX Runtime library path; the runner does not download or install one. The completed workspace pilot used a direct PowerShell named-pipe client and is recorded separately below.

```powershell
$root = (Get-Location).Path
python .\benchmarks\hermes_vs_memd\run_benchmark.py --prepare-dataset
python .\benchmarks\hermes_vs_memd\run_benchmark.py `
  --pilot-memd `
  --memd-exe "$root\memd\target-gnu\release\memd.exe" `
  --model-dir "$root\memd\models\all-MiniLM-L6-v2" `
  --ort-dylib "$root\memd\onnxruntime\onnxruntime-win-x64-1.31.1\lib\onnxruntime.dll"
```

Each run gets a new uniquely named folder under `results/raw/`; it creates its own database and named pipe and terminates the daemon on exit. `daemon_working_set_peak_bytes` includes only the Rust process. It is not a full-system RAM metric.

## Full real agent A/B run

The architecture audit and report scaffold are complete, but a fair live agent A/B adapter has not been run. Prepare separate environments and separate empty `HERMES_HOME` directories for A, B, and optional C. Install each checkout's dependencies using the repository-supported environment setup. Configure the same OAuth subscription independently through Hermes' normal authentication flow in each isolated home. Select the same provider/model, verify them in the first stream event, and configure A's native supported memory and B's `hermes-memd` provider with the same dataset through each implementation's supported ingestion path. Do not point either configuration at a real profile or database.

The user-side preflight confirmed Python 3.14.0 and found the fork CLI, while the pinned upstream `.venv` CLI is absent. To build an isolated upstream environment without writing into the baseline checkout, run this from a normal PowerShell session. It stops if the output directory already exists and does not touch OAuth files:

```powershell
$ErrorActionPreference = 'Stop'
$root = 'E:\AI_Project_Sem3\harmes-fork'
$baseline = 'E:\AI_Project_Sem3\hermes-baseline'
$python = Join-Path $root '.memd-test-venv\Scripts\python.exe'
$upstreamEnv = Join-Path $root 'benchmarks\hermes_vs_memd\envs\upstream'
if (Test-Path $upstreamEnv) { throw "Refusing to replace existing environment: $upstreamEnv" }
& $python -m pm.build_env --source $baseline --out $upstreamEnv --group dev --group test
if ($LASTEXITCODE -ne 0) { throw 'Upstream Hermes environment build failed.' }
Test-Path (Join-Path $upstreamEnv 'Scripts\hermes.exe')
```

This prepares the genuine pinned checkout's CLI only; it does not seed memories or make model calls. The five-task pilot must wait for equivalent A/B seeding and memory-source event verification in the runner.

The earlier one-query CLI example below is superseded by the source-level pilot runner. The fork's generated `hermes.exe` points to a missing managed runtime, so do not use that old CLI invocation:

```powershell
$root = (Get-Location).Path
$bench = Join-Path $root 'benchmarks\hermes_vs_memd'
$python = (Get-Command python).Source
& $python (Join-Path $bench 'run_benchmark.py') --agent-task --system A `
  --cli 'E:\AI_Project_Sem3\hermes-baseline\.venv\Scripts\hermes.exe' `
  --home (Join-Path $bench 'profiles\A') --question-id exact-00007 `
  --scenario short-recall --repetition 1
```

The first source-level warm-up was attempted later; see the final status below. It currently stops before measured repetitions because the fork worker returned code 1 without a model/usage receipt and the upstream call used 17,300 tokens.

The 100-record token-free memd component pilot is under `results/raw/pilot-real-20261117T184023-3461f09a/`; it is not A/B evidence. Python 3.14.0 and isolated A/B environments are prepared. A subsequent upstream-only warm-up used `openai-codex` / `gpt-6-luna` and consumed 17,300 provider-reported tokens. The fork worker exited before reporting a model or usage receipt, so no measured A/B calls ran. See `REPORT.md` and `results/raw/first-real-warmup-20261117.json`.

The source-level pilot scripts are `pilot_prepare.py`, `pilot_seed_worker.py`, `pilot_agent_worker.py`, and `run_pilot_live.py`. The latter creates unique synthetic profiles under `%LOCALAPPDATA%\hermes\profiles`, seeds 100 records through native Hermes and the Rust provider, runs one warm-up per system, and only then starts measured repetitions if both warm-ups verify provider, model, and memory source. A warm-up can be run with:

```powershell
$python = 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe'
& $python 'E:\AI_Project_Sem3\harmes-fork\benchmarks\hermes_vs_memd\run_pilot_live.py' --warmups-only
```

Do not start measured repetitions until the fork startup failure is safely diagnosed and the upstream token usage is judged acceptable. The raw warm-up artifact contains worker output; it was not inspected after automatic review blocked reading it due possible OAuth/session material. Use the separate sanitized receipt for status and usage.

### First real agent call from normal PowerShell

From the repository root, use the Python 3.14 interpreter and prepare an isolated benchmark home. Do not copy `auth.json`. Confirm the homes contain only synthetic benchmark data before running. The baseline CLI and fork CLI must already be installed in their own environments.

```powershell
$root = (Get-Location).Path
$bench = Join-Path $root 'benchmarks\hermes_vs_memd'
$python = (py -3.14 -c "import sys; print(sys.executable)")
if ($LASTEXITCODE -ne 0) { throw 'Python 3.14 is not installed or available to py.exe.' }
& $python (Join-Path $bench 'run_benchmark.py') --agent-task --system A `
  --cli (Join-Path $bench 'envs\upstream\Scripts\hermes.exe') `
  --home (Join-Path $bench 'profiles\A') --question-id exact-00007 `
  --scenario short-recall --repetition 1
```

Repeat with B's CLI and isolated home. If the baseline CLI does not support `openai-codex` / `gpt-6-luna`, stop and record that incompatibility rather than switching models or providers. This first call proves the real provider path; it does not establish the full five-repeat suite.

Use at least five measured repetitions per scenario, preceded by a separate warm-up, alternate A/B order, preserve each raw provider stream, and stop if provider/model validation fails. Capture every parent, child, and daemon process exactly once for whole-system RAM; do not sum shared memory twice. Provider-reported usage and local estimates must be stored as distinct fields. A memory recall ranking score does not replace end-to-end answer correctness.

## Report

```powershell
python .\benchmarks\hermes_vs_memd\generate_report.py
```

The generator updates `REPORT.md`, `results/summary.csv`, and the eight SVG charts. Empty or unsupported measurements remain N/A; an empty chart is labeled “No measured data.” The formulas are:

- Change (%) = `(Modified - Original) / Original * 100`
- Savings (%) = `(Original - Modified) / Original * 100`

Zero baselines and missing/non-comparable observations are N/A. Never treat the memd-only pilot as A/B evidence.

## Current scope and known limits

- Existing `memd/scripts/measure.py` measures daemon RPC/RSS on Unix socket or TCP; this benchmark's pilot supports Windows named pipes and an isolated database.
- Token usage needs real model responses; no local tokenizer estimate is substituted for provider-reported counts.
- Current memd ContextBuilder uses a padded rough token estimate because the Hermes memory provider boundary does not expose a selected tokenizer.
- Learning is excluded: the audited Prime-like module is not active in the agent loop. Team B's independent AVO implementation is left untouched.
- Baseline C is an optional ablation and is not allowed to replace the pinned upstream A comparison.
