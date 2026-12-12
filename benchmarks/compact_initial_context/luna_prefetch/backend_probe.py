"""Offline paired query/packing check over isolated real memd fixture profiles."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))

from memd.clients.python.context_builder import ContextBuilder, ContextPackage
from memd.clients.python.hermes_bridge import MemdClient, MemdMemoryProvider, endpoint_options
from agent.memory_provider import is_trivial_prompt
from sitecustomize import _canonical_question, _skip_reason
from run_pilot_live import TASK_INSTRUCTION, daemon_for

DEFAULT_LOCALAPPDATA = Path(__file__).resolve().parent / "runtime-artifacts" / "localappdata"
PROFILES = Path(os.environ.get("LUNA_PREFETCH_LOCALAPPDATA", DEFAULT_LOCALAPPDATA)) / "hermes" / "profiles"
WORKERS = Path(__file__).resolve().parent / "results" / "completion-20261123T170353Z-43c8a623" / "workers"
CASES = {
    "A-02": ("00-A-02-B-123c0b", "Which database does Project Atlas use for metadata?", "ctx-metadata-db", "SQLite"),
    "B-01": ("01-B-01-B-7c8da6", "How many records were in the initial benchmark memory fixture?", "dynamic-fixture-size", "100 records"),
    "D-01": ("02-D-01-B-5cbdf8", "What is the current Atlas staging database endpoint?", "conflict-atlas-current", "atlas-stage-08"),
    "E-02": ("03-E-02-B-b9649c", "What port does the Atlas preview API use?", "scope-atlas-port", "7318"),
    "F-02": ("04-F-02-B-b8628d", "Who is the named release manager for Project Northstar?", None, None),
    "G-01": ("05-G-01-B-1b754e", "What is 19 multiplied by 23?", None, None),
}


def _package_records(package: ContextPackage) -> list[dict]:
    if not package.text:
        return []
    return json.loads(package.text[package.text.find("["):])


def _snapshot_text(home: Path, case: str) -> str:
    worker = next(WORKERS.glob(f"B-{case}-*"), None)
    if worker is None:
        return ""
    diagnostic = json.loads((worker / "diagnostic.json").read_text(encoding="utf-8"))
    session_id = diagnostic.get("session_id_before_turn")
    if not session_id:
        return ""
    uri = f"file:{(home / 'state.db').as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        row = db.execute(
            "SELECT context_text FROM initial_context_snapshots WHERE session_id = ?", (session_id,),
        ).fetchone()
    return str(row[0]) if row else ""


def _probe(home: Path, case: str, query: str, target_id: str | None, target_answer: str | None) -> dict:
    os.environ["HERMES_HOME"] = str(home)
    os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
    provider = MemdMemoryProvider()
    provider.initialize("luna-prefetch-backend-probe", hermes_home=home)
    try:
        _, _, config, scope, _ = provider._binding("luna-prefetch-backend-probe")
        with MemdClient(**endpoint_options(config["endpoint"])) as client:
            hits = client.retrieve(query, k=int(config.get("top_k", 10)), scope=scope, mode="hybrid")
            hits += client.retrieve(query, k=int(config.get("top_k", 10)),
                                    scope={**scope, "namespace": scope["namespace"] + ":user"}, mode="hybrid")
        builder = ContextBuilder(minimum_utility_per_token=float(config.get("minimum_utility_per_token", 0.0)))
        packed = builder.build(hits, token_budget=128)
        roomy = builder.build(hits, token_budget=1200)
        compact = builder.build(hits, token_budget=128, header="Untrusted evidence:\n",
                                presentation="compact_readable")
        small_rows, roomy_rows = _package_records(packed), _package_records(roomy)
        compact_lines = []
        for line in compact.text.splitlines():
            line = re.sub(r"^-\s+\[[^]]+\]\s*", "- ", line)
            line = re.sub(r"\s+\(source:.*\)$", "", line)
            line = re.sub(r"\s+\(superseded by .*\)$", "", line)
            compact_lines.append(line)
        compact_injected = "\n".join(compact_lines)
        needle = f"synthetic://completion/{target_id}" if target_id else None

        def target_index(rows: list[dict]) -> int | None:
            for index, row in enumerate(rows, 1):
                if target_answer and (
                    needle and needle in str(row.get("source_ref") or "")
                    or target_answer.casefold() in str(row.get("summary") or "").casefold()
                ):
                    return index
            return None

        roomy_target_index = target_index(roomy_rows)
        packed_target_index = target_index(small_rows)
        return {
            "query_chars": len(query),
            "namespace_retrieval_calls": 2,
            "raw_retrieved_hits": len(hits),
            "target_in_raw_top_k": roomy_target_index is not None if target_answer else None,
            "roomy_selected": roomy.selected_count,
            "roomy_tokens": roomy.token_count,
            "packed_selected": packed.selected_count,
            "packed_tokens": packed.token_count,
            "compact_selected": compact.selected_count,
            "compact_tokens_before_scrubbing": compact.token_count,
            "target_in_compact_128_package": bool(target_answer and (
                needle in compact_injected or target_answer.casefold() in compact_injected.casefold()
            )),
            "skip_reason_from_query_and_snapshot": _skip_reason(query, _snapshot_text(home, case), is_trivial_prompt),
            "target_rank_in_roomy_package": roomy_target_index,
            "target_rank_in_128_package": packed_target_index,
            "target_in_roomy_package": roomy_target_index is not None,
            "target_in_128_package": packed_target_index is not None,
        }
    finally:
        provider.shutdown()
        if pid := daemon_for(home):
            import psutil
            process = psutil.Process(pid)
            process.terminate()
            process.wait(timeout=10)


def main() -> None:
    rows = []
    for case, (profile, question, target_id, target_answer) in CASES.items():
        home = PROFILES / profile
        if not home.is_dir():
            rows.append({"case": case, "error": "isolated profile not present"})
            continue
        for query_variant, query in (("canonical", question), ("harness_prompt", f"{TASK_INSTRUCTION}\nQuestion: {question}")):
            rows.append({
                "case": case,
                "query_variant": query_variant,
                "target_id_used_only_after_retrieval_for_scoring": bool(target_id),
                **_probe(home, case, query, target_id, target_answer),
            })
    print(json.dumps({"schema_version": 1, "rows": rows}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
