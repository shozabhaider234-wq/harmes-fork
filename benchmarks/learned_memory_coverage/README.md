# Learned memory coverage benchmark

This benchmark compares unchanged memd behavior, an advisory coverage receipt, and a strict request-local recall restriction. It uses the real GPT-6 Luna Hermes provider path and synthetic Rust memd profiles. It does not change production defaults.

Run the full matrix with:

```powershell
rtk proxy benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe benchmarks\learned_memory_coverage\run.py
```

Use `--case <name>` and `--treatment <none|advisory|strict>` to run focused live rows. Each run creates a uniquely named results directory and a disposable temporary OAuth home, which is removed on completion.

`pilot_agent_worker.py` compares the frozen snapshot text with `memory_inventory()` from both scoped namespaces. Inventory freshness is tracked by a per-session fingerprint outside the repository. A strict gate is applied only for `covered`; all other results keep recall available. `snapshot_coverage_check.py` treats clipped summaries and any ID/content mismatch as fail-open. The raw snapshot-builder truncation flag is retained as evidence but does not override exact full-inventory ID/content equality, since repeated fixed-query hits can set the flag even when every distinct record is present.
