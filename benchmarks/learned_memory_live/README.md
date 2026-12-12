# Learned memory live comparison

This experiment starts empty original-Hermes and fork profiles, gives each the same
ordinary user messages in order, then asks matched held-out questions in fresh sessions.
No memory writes, answer hints, or fixed memory queries are supplied by the harness.

Run from the repository root with the already configured benchmark interpreters:

```powershell
rtk proxy benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks\learned_memory_live\run.py
```

The existing Codex CLI OAuth is read read-only into a disposable Hermes auth home under the
system temp directory. That temporary credential copy and both profiles are removed at the
end of a run; credentials are never written to benchmark artifacts.
