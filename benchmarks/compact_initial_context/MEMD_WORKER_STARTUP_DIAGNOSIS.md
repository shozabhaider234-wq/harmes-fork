# memd Worker Startup Failure Diagnosis

## Finding

The pre-ready failure on the synthetic-capture path was caused by an import-path error in the benchmark worker. When Python runs `pilot_agent_worker.py` by filename, `sys.path[0]` points at `benchmarks/hermes_vs_memd`. Before the worker added the repository root to `sys.path`, its capture preflight imported `benchmarks.compact_initial_context.retrieval_guidance`. Reproducing that import with the worker directory as the script path raises:

```text
ModuleNotFoundError: No module named 'benchmarks'
```

The original failed worker did not preserve a diagnostic receipt because capture validation ran before the diagnostic `try` block. Its stdout and stderr were suppressed by the measurement harness. Therefore the old process did not directly record this exception; the import statement and its execution path were reproduced independently, yielding the exact exception above.

The new diagnostic handler was also fault-injected with a synthetic source root missing the capture helper. It exited 2 and wrote `failure_stage=synthetic_capture_validation`, `exception_class=ModuleNotFoundError`, the constrained missing-module name, a sanitized message, and a traceback frame containing only `pilot_agent_worker.py` plus line/function. Captured stderr was empty.

## Fix

`pilot_agent_worker.py` now adds the supplied source root to `sys.path` immediately before synthetic-capture validation. The validation is inside the worker's diagnostic exception handler. Startup failures now write an allowlisted receipt with the failure stage, exception class, constrained missing-dependency name, numeric OS error where present, DLL basenames, and traceback file basenames/line/function. Raw exception messages, arguments, prompts, environment values, and credentials are excluded.

The worker also has a benchmark-only `--startup-check-only` mode. It finishes normal agent and memd initialization, signals the ready handshake, then stops before calling the original `AIAgent.run_conversation` implementation. It completes the done/finish handshake and exits successfully. The runner passes its existing OAuth profile only to the read-only credential resolver; the startup-only branch makes no provider request.

## Verification

Using the fork benchmark Python, an isolated temporary synthetic memd profile, canonical question A-01, and synthetic request capture enabled:

| Check | Result |
|---|---|
| Capture validation stage reached | Yes |
| Ready handshake observed by parent | Yes |
| Worker ready flag | Yes |
| Done handshake observed | Yes |
| Worker exit code | 0 |
| `provider_call_started` | `false` |
| Native or memd memory-tool calls | 0 |
| Failure stage / exception | None |

This was a startup-only integration check, not a benchmark run. The modified focused test file passed: **11 passed**. No existing benchmark result, trace, fixture, or production memory code was modified.

## Source references

- [pilot_agent_worker.py](../hermes_vs_memd/pilot_agent_worker.py): `_safe_failure` (90), startup-check exception/CLI (107, 142–154), diagnostic-wrapped capture validation (168–193), ready interception before the original conversation method (717–773).
- [run_pilot_live.py](../hermes_vs_memd/run_pilot_live.py): `run_one` startup-only option and argument forwarding (57–109).
- [process_measurement.py](../hermes_vs_memd/process_measurement.py): parent ready/done handshake handling (177–184).
- [oneshot.py](../../hermes_cli/oneshot.py): one-shot re-raises `SystemExit` (310–320), allowing the startup-only control signal to reach the worker's safe handler.
- [test_retrieval_guidance_experiment.py](../../tests/agent/test_retrieval_guidance_experiment.py): privacy-safe import-failure receipt test (98).

The change is limited to benchmark worker diagnostics and startup verification. Normal benchmark turns retain their existing provider and memory behavior.
