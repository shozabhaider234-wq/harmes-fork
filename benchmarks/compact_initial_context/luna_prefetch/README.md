# Luna prefetch candidate

This benchmark-only prototype uses Hermes's existing `MemoryManager.prefetch_all`
turn-start seam. In a fork worker only, it performs a two-namespace `MemdClient`
lookup using the current user query, packs results with `ContextBuilder`'s
`compact_readable` presentation at 128 tokens, and injects summary text into the
current turn's user content. It omits record IDs and source references. The stable
system prompt and cached prefix are untouched.

Enable it only for an isolated benchmark invocation by adding this directory to
`PYTHONPATH` and setting `HERMES_LUNA_PREFETCH=1`. `sitecustomize.py` skips the
Original Hermes checkout because it has no `memd` provider source. Each provider
prefetch writes query hash/length, namespace read count, retrieved/selected
counts, selected token estimate, latency, and whether evidence was injected to
`$HERMES_HOME/luna-prefetch-trace.jsonl`. Query text, evidence, IDs and source refs
are not logged. Successful calls record two namespace retrievals; if recall throws
before returning, the count is `null` because the number of completed reads is
unknown, and the error class is retained.

The two synchronous reads happen even when no useful row is found; they must be
counted as candidate overhead. The B baseline's fixed broad initial-snapshot reads
remain in place. This prototype does not gate the memory tool, so necessary recall
remains available. It is not a measured provider result until a full A/B/C run
records first decisions and usage receipts under identical fixtures and tools.

Minimal enablement for a benchmark Python process:

```powershell
rtk proxy benchmarks\hermes_vs_memd\envs\fork-py3140\Scripts\python.exe `
  benchmarks\compact_initial_context\luna_prefetch\run_candidate.py `
  --architectures B --question-ids A-02 E-02 D-01 B-01 F-02 G-01 `
  --question-timeout-seconds 300 --max-iterations 6
```
