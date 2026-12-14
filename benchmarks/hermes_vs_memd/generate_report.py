"""Summarize measured JSON outputs. Missing measurements remain N/A."""

from __future__ import annotations

import csv
import json
import math
import statistics
from pathlib import Path
from run_benchmark import hardware_facts, rust_version

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"
RESULTS = HERE / "results"
METRICS = ("idle_ram_bytes", "peak_ram_bytes", "input_tokens", "output_tokens", "total_tokens",
           "retrieval_latency_ms", "context_formation_ms", "task_completion_ms", "recall_at_5",
           "answer_accuracy", "storage_bytes", "daemon_idle_working_set_bytes",
           "daemon_peak_working_set_bytes", "pilot_ingest_total_ms", "pilot_ingest_median_ms",
           "retrieval_hit_at_5")
CHARTS = {
    "ram_vs_agents": ("Total RAM versus concurrent agents", "peak_ram_bytes", "concurrent_agents"),
    "ram_vs_dataset": ("Peak RAM versus memory dataset size", "peak_ram_bytes", "dataset_size"),
    "input_tokens": ("Input tokens per task", "input_tokens", "scenario"),
    "total_tokens": ("Total tokens per task", "total_tokens", "scenario"),
    "retrieval_latency": ("Retrieval latency versus dataset size", "retrieval_latency_ms", "dataset_size"),
    "completion_time": ("Task completion time", "task_completion_ms", "scenario"),
    "retrieval_accuracy": ("Retrieval accuracy", "recall_at_5", "dataset_size"),
    "change": ("Percentage change or regression", "change_pct", "metric"),
}


def load_rows() -> list[dict]:
    rows = []
    if not RAW.exists():
        return rows
    for path in sorted(RAW.rglob("result.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("warmup"):
            continue
        if doc.get("system") == "B-memd-only" and doc.get("raw_measurements"):
            rows.append({"run_id": doc.get("run_id", path.parent.name),
                         "system": "B-memd-only", "scenario": "component-pilot",
                         "dataset_size": doc.get("records_ingested"),
                         "daemon_idle_working_set_bytes": doc.get("idle_daemon_working_set_bytes"),
                         "daemon_peak_working_set_bytes": doc.get("daemon_peak_sampled_working_set_bytes"),
                         "pilot_ingest_total_ms": doc.get("ingest_total_ms"),
                         "pilot_ingest_median_ms": doc.get("ingest_median_ms"),
                         "retrieval_latency_ms": doc["raw_measurements"].get("retrieval_latency_ms"),
                         "retrieval_hit_at_5": int(bool(doc.get("hit_at_5"))),
                         "storage_bytes": doc.get("database_bytes"),
                         "provider_calls": doc.get("provider_calls", 0)})
            continue
        for key, value in doc.items():
            if key == "metrics" and isinstance(value, list):
                for item in value:
                    row = {"run_id": doc.get("run_id", path.parent.name),
                           "system": doc.get("system", "unknown"), **item}
                    if "retrieval_latency_ms" not in row and "retrieval_ms" in row:
                        row["retrieval_latency_ms"] = row["retrieval_ms"]
                    if "peak_ram_bytes" not in row and doc.get("daemon_working_set_peak_bytes") is not None:
                        row["peak_ram_bytes"] = doc["daemon_working_set_peak_bytes"]
                    if "storage_bytes" not in row and doc.get("database_bytes") is not None:
                        row["storage_bytes"] = doc["database_bytes"]
                    if "recall_at_5" not in row and "hit_at_5" in row:
                        row["recall_at_5"] = int(bool(row["hit_at_5"]))
                    rows.append(row)
            elif key == "measurements" and isinstance(value, list):
                for item in value:
                    rows.append({"run_id": doc.get("run_id", path.parent.name),
                                 "system": doc.get("system", "unknown"), **item})
    return rows


def svg_chart(title: str, rows: list[dict], metric: str, group: str) -> str:
    width, height = 900, 430
    if not rows:
        body = '<text x="450" y="220" text-anchor="middle" fill="#666">No measured data</text>'
    else:
        groups = sorted({str(r.get(group, "unknown")) for r in rows})
        systems = sorted({str(r.get("system", "unknown")) for r in rows})
        values = []
        for r in rows:
            try:
                v = float(r[metric])
                if math.isfinite(v):
                    values.append(v)
            except (KeyError, TypeError, ValueError):
                pass
        if not values:
            body = '<text x="450" y="220" text-anchor="middle" fill="#666">No measured data</text>'
        else:
            vmax = max(values) or 1
            plot_y, plot_h, plot_x, plot_w = 70, 270, 90, 760
            chunk = plot_w / max(1, len(groups))
            bw = min(44, chunk / (len(systems) + 1))
            shapes = [f'<line x1="{plot_x}" y1="{plot_y+plot_h}" x2="{plot_x+plot_w}" y2="{plot_y+plot_h}" stroke="#555"/>']
            for gi, label in enumerate(groups):
                center = plot_x + chunk * (gi + .5)
                shapes.append(f'<text x="{center}" y="{plot_y+plot_h+22}" text-anchor="middle" font-size="11">{label}</text>')
                for si, system in enumerate(systems):
                    matches = []
                    for row in rows:
                        if str(row.get(group, "unknown")) == label and str(row.get("system", "unknown")) == system:
                            try: matches.append(float(row[metric]))
                            except (KeyError, TypeError, ValueError): pass
                    if matches:
                        value = statistics.mean(matches)
                        bar_h = value / vmax * plot_h
                        x = center + (si - (len(systems)-1)/2) * (bw + 4) - bw/2
                        y = plot_y + plot_h - bar_h
                        color = ("#4472c4", "#ed7d31", "#70ad47")[si % 3]
                        shapes.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bar_h:.1f}" fill="{color}"/>')
            for i, system in enumerate(systems):
                x = plot_x + i * 170
                color = ("#4472c4", "#ed7d31", "#70ad47")[i % 3]
                shapes.append(f'<rect x="{x}" y="25" width="12" height="12" fill="{color}"/><text x="{x+18}" y="36" font-size="12">{system}</text>')
            body = "".join(shapes)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
            f'<rect width="100%" height="100%" fill="white"/><text x="450" y="24" text-anchor="middle" font-size="18">{title}</text>{body}</svg>\n')


def aggregate(rows: list[dict]) -> list[dict]:
    out = []
    dims = ("scenario", "dataset_size", "concurrent_agents")
    groups = {}
    for row in rows:
        key = tuple(row.get(k) for k in dims)
        groups.setdefault(key, []).append(row)
    for key, group in groups.items():
      for system in sorted({str(r.get("system", "unknown")) for r in group}):
        for metric in METRICS:
            vals = []
            for row in group:
                if str(row.get("system", "unknown")) == system:
                    try:
                        value = float(row[metric])
                        if math.isfinite(value): vals.append(value)
                    except (KeyError, TypeError, ValueError):
                        pass
            if vals:
                entry = dict(zip(dims, key))
                entry.update({"system": system, "metric": metric, "n": len(vals),
                              "mean": statistics.mean(vals), "median": statistics.median(vals),
                              "stdev": statistics.stdev(vals) if len(vals) > 1 else None,
                              "p95": sorted(vals)[math.ceil(len(vals) * .95) - 1] if len(vals) >= 20 else None,
                              "p99": sorted(vals)[math.ceil(len(vals) * .99) - 1] if len(vals) >= 100 else None,
                              "min": min(vals), "max": max(vals),
                              "absolute_change": None, "change_pct": None, "savings_pct": None})
                baseline = [v for r in group if r.get("system") == "A" for v in [r.get(metric)] if isinstance(v, (int, float))]
                modified = [v for r in group if r.get("system") == "B" for v in [r.get(metric)] if isinstance(v, (int, float))]
                if baseline and modified:
                    a, b = statistics.mean(baseline), statistics.mean(modified)
                    entry["absolute_change"] = b - a
                    if a != 0:
                        entry["change_pct"] = (b - a) / a * 100
                        entry["savings_pct"] = (a - b) / a * 100
                out.append(entry)
    return out


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    rows = load_rows()
    summary = aggregate(rows)
    with (RESULTS / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=("system", "scenario", "dataset_size", "concurrent_agents", "metric", "n", "mean", "median", "stdev", "p95", "p99", "min", "max", "absolute_change", "change_pct", "savings_pct"))
        writer.writeheader()
        writer.writerows(summary)
    charts = HERE / "charts"
    charts.mkdir(exist_ok=True)
    for name, (title, metric, group) in CHARTS.items():
        chart_rows = [r for r in rows if r.get("system") in ("A", "B")]
        (charts / f"{name}.svg").write_text(svg_chart(title, chart_rows, metric, group), encoding="utf-8")
    preflight_path = RAW / "preflight-host.json"
    preflight = json.loads(preflight_path.read_text(encoding="utf-8")) if preflight_path.exists() else {}
    host = {**hardware_facts(), **{k: v for k, v in preflight.items()
                                   if k in {"os", "python", "logical_processors", "physical_cores",
                                            "cpu_model", "total_ram_bytes"}}}
    env_path = RAW / "preflight-environment-20261117.json"
    env = json.loads(env_path.read_text(encoding="utf-8")) if env_path.exists() else {}
    rust_version_info = preflight.get("rust") or rust_version()
    table_metrics = (("Idle RAM", "idle_ram_bytes", "RAM"), ("Peak RAM", "peak_ram_bytes", "RAM"),
                     ("Input tokens", "input_tokens", "tokens"), ("Total tokens", "total_tokens", "tokens"),
                     ("Retrieval latency", "retrieval_latency_ms", "latency"),
                     ("Task completion time", "task_completion_ms", "latency"),
                     ("Recall@5", "recall_at_5", "accuracy"), ("Answer accuracy", "answer_accuracy", "accuracy"),
                     ("Storage size", "storage_bytes", "storage"))
    comparison_lines = []
    for label, metric, kind in table_metrics:
        a = next((r["mean"] for r in summary if r["system"] == "A" and r["metric"] == metric and all(r[k] is None for k in ("scenario", "dataset_size", "concurrent_agents"))), None)
        b = next((r["mean"] for r in summary if r["system"] == "B" and r["metric"] == metric and all(r[k] is None for k in ("scenario", "dataset_size", "concurrent_agents"))), None)
        if a is None or b is None or a == 0:
            av, bv, change, interp = "N/A", "N/A", "N/A", "Not measured / non-comparable"
        else:
            pct = (b - a) / a * 100
            av, bv, change = f"{a:.3f}", f"{b:.3f}", f"{pct:+.2f}%"
            interp = ("Better" if pct < 0 else "Worse") if kind in ("RAM", "tokens", "latency", "storage") else ("Better" if pct > 0 else "Worse")
        comparison_lines.append(f"| {label} | {av} | {bv} | {change} | {interp} |")
    comparison_table = "\n".join(comparison_lines)
    paired = {}
    for entry in summary:
        group = (entry["scenario"], entry["dataset_size"], entry["concurrent_agents"], entry["metric"])
        paired.setdefault(group, {})[entry["system"]] = entry
    detail_lines = []
    for (scenario, size, agents, metric), systems in sorted(paired.items(), key=lambda item: str(item[0])):
        if "A" not in systems or "B" not in systems:
            continue
        a, b = systems["A"]["mean"], systems["B"]["mean"]
        change = b - a
        pct = (change / a * 100) if a else None
        savings = (-change / a * 100) if a else None
        detail_lines.append(f"| {scenario or 'N/A'} | {size or 'N/A'} | {agents or 'N/A'} | {metric} | {a:.3f} | {b:.3f} | {change:+.3f} | {pct:+.2f}% | {savings:+.2f}% |" if pct is not None else f"| {scenario or 'N/A'} | {size or 'N/A'} | {agents or 'N/A'} | {metric} | {a:.3f} | {b:.3f} | {change:+.3f} | N/A | N/A |")
    detail_table = "\n".join(detail_lines) or "| N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |"
    pilot = next((r for r in rows if r.get("system") == "B-memd-only"), None)
    if pilot:
        pilot_summary = ("| memd daemon idle working set | {idle:.2f} MiB |\n"
                         "| memd daemon sampled peak working set | {peak:.2f} MiB |\n"
                         "| 100-record ingestion total | {ingest:.3f} ms |\n"
                         "| per-record ingestion median | {median:.3f} ms |\n"
                         "| one retrieval request | {retrieval:.3f} ms |\n"
                         "| database footprint | {storage:.2f} MiB |\n"
                         "| one-query hit@5 | {hit} |\n"
                         "| provider calls / model tokens | 0 / N/A |".format(
                             idle=pilot["daemon_idle_working_set_bytes"] / (1024**2),
                             peak=pilot["daemon_peak_working_set_bytes"] / (1024**2),
                             ingest=pilot["pilot_ingest_total_ms"], median=pilot["pilot_ingest_median_ms"],
                             retrieval=pilot["retrieval_latency_ms"],
                             storage=pilot["storage_bytes"] / (1024**2), hit=bool(pilot["retrieval_hit_at_5"])))
    else:
        pilot_summary = "| No memd-only pilot result found | N/A |"
    report = f'''# Benchmark report: upstream Hermes versus Harmes + memd

## A. Executive summary

No fair, real A/B agent benchmark has been completed. The real memd component pilot ran, and one upstream Hermes warm-up made a real `openai-codex` / `gpt-6-luna` request. Harmes + memd did not produce a model/usage receipt, so the run is non-comparable and no improvement is claimed. The upstream warm-up used 17,300 provider-reported tokens; execution stopped before measured repetitions.

## B. Environment and methodology

- Upstream: genuine `NousResearch/hermes-agent`, commit `f42f579cf8bac4918ac9599bece71618afadd846` (local checkout clean).
- Modified fork source HEAD: `76f29c4bfe8e8fd17e832a074afd1578ad0fcdd3`; working tree contains pre-existing modifications and untracked artifacts. No files outside `benchmarks/hermes_vs_memd/` were changed by this benchmark task.
- Requested provider/model: `openai-codex` / `gpt-6-luna`; one upstream warm-up reported both values and completed. The fork produced no provider/model receipt. The wrapper forced read-only Codex credential resolution and did not copy or print credentials.
- Dataset: 10,000 deterministic, non-sensitive synthetic facts, with 100 and 1,000 prefixes; see `dataset/`.
- Pilot procedure: token-free Rust daemon, named-pipe requests, real local MiniLM ONNX embedding runtime, and a fresh isolated SQLite database; 100 synthetic records and one exact query. Results appear below. Daemon working set is not whole-system/process-tree RAM.
- Repetitions: no A/B scenario repetitions; the component pilot used one run (100 ingestion observations and one retrieval observation), so it does not support tail-latency estimates.
- Host metadata: {host.get('os')}; CPU {host.get('cpu_model') or 'N/A'}; {host.get('physical_cores') or 'N/A'} physical cores; {host.get('logical_processors') or 'N/A'} logical processors; {f"{host['total_ram_bytes'] / (1024**3):.2f} GiB" if host.get('total_ram_bytes') else 'N/A'} installed RAM; Python {host.get('python')}; {rust_version_info}. CPU model, logical processor count, Windows build, and installed RAM came from local registry/OS APIs; physical core count was unavailable.
- Environment setup receipt: isolated upstream and fork Python 3.14.0 environments were built under `benchmarks/hermes_vs_memd/envs/`; Rust was {env.get('rust_elevated_environment', 'not recorded in the elevated process')}, though the user's normal PowerShell reported `rustc` absent from PATH. The preflight receipt is `results/raw/preflight-environment-20261117.json`.
- memd code configures SQLite WAL, synchronous FULL, foreign keys, a 5-second busy timeout, 4 MiB page cache (`cache_size=-4096`), mmap disabled, file-backed temp storage, and schema version 3. The embedding config is local `all-MiniLM-L6-v2` (384 dimensions, mean pooling) via ONNX, CPU inference bounded to two intra-op threads; runtime DLL version 1.31.1.20261023.4.41d4d61 was loaded from the repository bundle.
- Agent runner limitation: the user's normal PowerShell confirms Python 3.14.0 works. Its first `--host-info` attempt exposed an unnecessary hard dependency on `rustc` being on `PATH`; the runner now treats the compiler as optional because a prebuilt daemon can be run without it. The Python/Rust process checks made no model calls.
- The upstream environment was built at `benchmarks/hermes_vs_memd/envs/upstream-py3140` from the pinned baseline without modifying that checkout; its Python is 3.14.0. The fork has a separate Python 3.14.0 environment at `envs/fork-py3140`. Its generated `hermes.exe` fails before CLI startup because the managed launcher points to a missing Codex LocalCache runtime. The fork's supported `hermes_cli.oneshot.run_oneshot` module is importable directly. A source-level pilot now creates synthetic profiles, instruments native-memory/memd retrieval, and samples the worker plus daemon working sets; B did not complete warm-up, so its runtime metrics are unavailable.
- A read-only Codex OAuth availability check returned `authenticated: true` for both source trees using hypothetical isolated profile paths under the supported `%LOCALAPPDATA%\\hermes\\profiles` namespace; that check created no profile and made no provider request. The subsequent warm-up created unique synthetic-only profile homes. No token was copied, printed, or refreshed. The preflight is recorded in `results/raw/preflight-environment-20261117.json`.
- Provider token usage is verified for one upstream warm-up only. B usage and concurrent-agent topology remain unavailable.

### Implementation audit (repository evidence)

| Component | Status | Evidence / limits |
|---|---|---|
| Rust memd daemon and SQLite store | Implemented and exercised in the component pilot | Real daemon, fresh DB, and 100 records; one small pilot. |
| Python MemdClient / named pipe | Implemented but unverified in the component pilot | Pilot requests used a PowerShell named-pipe client; no Hermes session. |
| Hermes memory provider | Implemented but unverified in a live agent session | `hermes_bridge.py` implements the provider and explicit remember/recall; agent runtime was not launchable. |
| Hybrid/semantic retrieval | Implemented and exercised in the component pilot | Real local ONNX MiniLM embeddings and hybrid retrieval; one query hit expected ID in top 5. |
| Persistent memory and session storage | Implemented but unverified in this run | memd owns a separate SQLite memory DB; Hermes session history remains in Hermes state DB. Upstream native memory uses its file-backed `MEMORY.md` / `USER.md` store. |
| ContextBuilder and token budgeting | Implemented but unverified in this run | Deterministic selection/clip, provenance and diagnostics; Hermes rough token estimate padded 25%. Tests exist but were not run. |
| Memory extraction/ingestion | Partially implemented | Explicitly selected facts can be ingested. Integration docs state ordinary turns are not automatically copied/embedded (`sync_turn` no-op); no automatic extractor is claimed. |
| Provenance and isolation | Implemented but unverified for live profile isolation | Source references and profile-derived namespace; read-only source lookup. A-to-B-to-A live test not run. |
| Subagent read-only memory | Implemented in the current working tree but unverified | Modified, uncommitted changes in `agent/agent_init.py`, `agent/memory_manager.py`, `tools/delegate_tool.py`; new subagent tests exist. Not present in pinned baseline by construction. |
| Prime-inspired context formation | Partially implemented / naming resemblance only | ContextBuilder is deterministic value-per-estimated-token selection with bounded context; no evidence of a Prime algorithm. |
| Prime-inspired learning | Not implemented as an active learning loop | `prime_learning.py` stores/proposes/validates artifacts, but no active runtime caller was found. No learning comparison. Team B AVO code was not modified. |
| Existing performance scripts and logs | Measurement scripts implemented; existing run logs not found in benchmark-local scope | `memd/scripts/measure.py`, storage/context benchmark scripts; not a whole-system A/B harness. Tests were not run. Benchmark-local search found no session/usage logs before this task. |

### Planned scenario execution status

| Scenario/workload | Status |
|---|---|
| A: short conversation | Not run; no supported isolated Python agent runtime |
| B: long conversation | Not run; no isolated authenticated profile |
| C: multi-session recall | Not run; memory seeding and provider execution unavailable |
| D: 1,000 / 10,000 memory recall | Agent comparison not run; component pilot covered 100 memd records |
| E: delegated memory task | Not run; requires live agent and process-tree/token accounting |
| F: constrained context budget | Not run; requires equivalent live profiles and provider tokens |
| Long-running multi-session workload | Not run |
| Learning-system comparison | Not run; Team A active learning loop not implemented |

### First live warm-up (not an A/B measurement)

| System | Provider / model | Calls | Input tokens | Output tokens | Total tokens | Correct | Memory source verified |
|---|---|---:|---:|---:|---:|---|---|
| Original Hermes | `openai-codex` / `gpt-6-luna` | 1 | 17,288 | 12 | 17,300 | Yes | Yes; native prompt loaded 100 entries |
| Harmes + memd | No model receipt | N/A | N/A | N/A | N/A | N/A | No; zero observed retrieval events |

The upstream call is retained as a warm-up only and excluded from `summary.csv` comparisons. It is evidence that the pinned upstream environment and existing Codex OAuth path can execute the requested model. The fork worker exited with code 1 before a usage receipt; its raw stdout/stderr were not inspected after automatic review blocked that read because it could reveal OAuth/session material. The fork database seeding command returned successfully, but the 100-record inventory was not independently verified. No measured repetitions ran.

### Comparison table

| Metric | Original Hermes | Harmes + memd | Change | Interpretation |
|---|---:|---:|---:|---|
{comparison_table}

## C. Detailed performance analysis

| Scenario | Dataset | Agents | Metric | Original A mean | Modified B mean | Absolute change | Change % | Savings % |
|---|---:|---:|---|---:|---:|---:|---:|---:|
{detail_table}

RAM efficiency, token efficiency, end-to-end latency, context formation, comparable retrieval quality, subagent concurrency, multi-session behavior, long-running growth, and learning remain unmeasured unless a matched A/B row appears above. Any `B-memd-only` measurements in `results/raw/` validate the local engine path only and must not be read as A/B results.

### Standalone memd component pilot (not an A/B result)

| Measurement | Observed |
|---|---:|
{pilot_summary}

The hit@5 value is one query's expected-record hit, not a Recall@5 estimate or answer correctness. Working-set values include only the memd daemon. The raw event file preserves per-record ingestion latencies.

## D. Visualizations

The eight SVG files in `charts/` are generated from raw measurements. Empty charts explicitly say “No measured data”; component-only rows are not presented as A/B comparisons.

## E. Bottleneck analysis

No A/B bottleneck is identifiable without measurements. The component pilot recorded a 1,724,416-byte database footprint after 100 records, 19.857 ms for one retrieval, and 128.97 MiB idle / 134.03 MiB sampled peak daemon working set. One run cannot establish scaling or bottleneck cause. The architecture audit identifies one concrete token-accounting limit: the provider boundary uses a padded rough estimate rather than provider tokenizer counts. The docs also establish that extraction is explicit, so extraction-call costs cannot be benchmarked as an active feature yet.

## F. Conclusion

1. RAM saved/added: N/A. No comparable whole-process RAM samples were collected.
2. Input/total tokens saved: N/A. One upstream warm-up used 17,288 input and 17,300 total tokens; there is no valid B value.
3. Retrieval faster/slower: N/A comparatively.
4. Dataset scaling advantage: not established.
5. Concurrency overhead: not established.
6. Retrieval quality: not established end to end.
7. Whether daemon cost is justified: no evidence yet.
8. Next step: diagnose the fork worker's code-1 startup without exposing raw OAuth/session logs, verify the B inventory and retrieval event, and only then rerun a single warm-up. Do not scale to 15 tasks per side until the token use is acceptable.

## G. Blockers and reproducibility

- One real upstream warm-up was attempted after the isolated-profile OAuth checks. It reported the requested provider/model and 17,300 tokens. The fork process exited before reporting model/usage. The component pilot remains token-free. No credentials were copied, printed, refreshed, or changed by the benchmark wrapper.
- The first live pilot created unique profile homes under `%LOCALAPPDATA%\\hermes\\profiles`, populated synthetic memory, and used an isolated memd database. The A side's loaded native memory count was verified as 100. The B-side seed operation completed, but its inventory count was not independently queried. No measured repetitions ran.
- Automatic approval review rejected the attempt to read raw worker stdout/stderr because those files could contain OAuth/session material. That raw log inspection was abandoned. The benchmark now writes a separate sanitized receipt and future runner outputs omit raw stdout/stderr. The cause of B's exit remains unverified.
- WMI access was denied, and the supplied baseline directory is outside the writable workspace. Git metadata was read with a per-command safe-directory option; no global Git setting was changed.
- New isolated benchmark homes were provisioned under `%LOCALAPPDATA%\\hermes\\profiles`; no existing profile or production memory database was modified. One authenticated upstream process ran successfully; the fork process did not produce a provider receipt. Isolated Python 3.14.0 environments exist under `benchmarks/hermes_vs_memd/envs/`, and the pinned upstream source was not modified.
- This report deliberately leaves comparative values N/A. After a safe B-side startup diagnosis and verified retrieval source event, repeat one warm-up and assess its actual token usage before measured repetitions.
'''
    (HERE / "REPORT.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
