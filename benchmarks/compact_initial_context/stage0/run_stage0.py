"""Stage 0: offline memory-visibility check against a real local memd. No model calls.

Plan: docs/research/memd-retrieval-procedural-isolation.md section 7.

Measures whether the facts each fixture question needs are visible in (a) the session
snapshot and (b) a simulated per-turn prefetch, and whether a relevance gate can skip
prompts that need no memory. It says nothing about what a model then does.

Production code used as is: build_initial_context, ContextBuilder, MemdClient, memd.exe
with MiniLM. Simulated here because it does not exist yet: the "plain" line format and
prefetch.

Run:  .memd-test-venv/Scripts/python.exe benchmarks/compact_initial_context/stage0/run_stage0.py
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from memd.clients.python.context_builder import ContextBuilder  # noqa: E402
from memd.clients.python.initial_context import _QUERIES, _eligible, build_initial_context  # noqa: E402
from memd.clients.python.memory_client import MemdClient  # noqa: E402

MEMD = ROOT / "memd" / "target-gnu" / "release" / "memd.exe"
MODEL = ROOT / "memd" / "models" / "all-MiniLM-L6-v2"
ORT = ROOT / "memd" / "onnxruntime" / "onnxruntime-win-x64-1.31.1" / "lib" / "onnxruntime.dll"
DATASET = HERE.parent / "model_recall_dataset.json"

SNAPSHOT_BUDGETS = (400, 800)  # 800 is what the earlier benchmark runs used
PREFETCH_K = (3, 5)
PREFETCH_BUDGETS = (80, 150, 250)
FORMATS = ("json", "compact_readable", "plain")
THRESHOLDS = tuple(round(0.15 + 0.05 * i, 2) for i in range(10))
CLIENT_LINE_LIMIT = 1_048_576  # MemdClient rejects longer responses
PROFILE_HASH = hashlib.sha256(b"stage0-profile").hexdigest()
SESSION = "synthetic-completion-fixture"

# Written for this check, not part of the original fixture. Several reuse store
# vocabulary on purpose: a gate that only matches words will inject on them.
EXTRA_NO_MEMORY = (
    "What does HTTP status code 404 mean?",
    "How do I open a port in an nginx config?",
    "Explain what a vector index is in one sentence.",
    "Write a Python function that reverses a string.",
    "What is the difference between SQLite and PostgreSQL?",
    "Convert 72 degrees Fahrenheit to Celsius.",
    "What does NDJSON stand for?",
    "Suggest a name for a new variable that stores a user's age.",
    "How does an HNSW graph work?",
    "What is the default port for HTTPS?",
    "Fix the grammar: 'They was going to the store.'",
    "Which AWS regions exist in Europe?",
    "thanks, that helps",
    "What is the square root of 144?",
    "How do notifications work on Android?",
)

# Also written for this check. The fixture questions repeat the stored wording; these
# do not. "H" items need the listed facts; the query is exactly what a user would type.
HARD_PROMPTS = (
    ("Deploy the Atlas preview build and set up its health check.", ["scope-atlas-port"]),
    ("Write the curl command that pings Atlas preview locally.", ["scope-atlas-port"]),
    ("And what about the region for Atlas?", ["scope-atlas-region"]),
    ("Where does Atlas run in prod?", ["scope-atlas-region"]),
    ("What does Atlas persist its bookkeeping data in?", ["ctx-metadata-db"]),
    ("Update the push sender so a quiet-hours wave is never too big.", ["ctx-notification-cap"]),
    ("I need to write the archive dumper. What should each file look like?", ["ctx-export-format"]),
    ("Point my staging config at the right Atlas database.", ["conflict-atlas-old"]),
    ("Which zone should the Borealis fixture deploy to?", ["ctx-borealis-code"]),
    # No entity at all: only the earlier conversation could say which port is meant.
    ("What about its port?", ["scope-atlas-port"]),
)


STOPWORDS = frozenset(
    "a an and are as at be been by can did do does for from has have how i if in is it its many much "
    "named of on only or our s should so that the their them then there these this to use used uses "
    "was we were what when where which who why will with would you your give name please".split()
)


def other_projects(count: int = 40) -> list[dict]:
    """Sibling facts about other projects: same attributes, different entity."""
    first = ("Cedar", "Delta", "Ember", "Falcon", "Granite", "Harbor", "Indigo", "Juniper")
    second = ("Ledger", "Relay", "Beacon", "Forge", "Orbit")
    names = [f"{a} {b}" for a in first for b in second][:count]
    templates = (
        ("fact", "Fact: {n} preview API listens on port {port}."),
        ("fact", "Fact: {n} production region is {region}."),
        ("decision", "Decision: Project {n} uses {db} for metadata storage."),
        ("decision", "Decision: Project {n} vector retrieval uses {index}."),
        ("fact", "Fact: the {n} staging database endpoint is {slug}-stage-{two:02d}."),
        ("decision", "Decision: {n} exports use {fmt}."),
        ("constraint", "Constraint: {n} notification batches are capped at {cap} devices per wave."),
    )
    regions = ("us-east-2", "ap-south-1", "eu-central-1", "sa-east-1", "ca-central-1")
    dbs = ("PostgreSQL", "MySQL", "DuckDB", "RocksDB")
    indexes = ("IVF-Flat", "ScaNN", "a flat index", "DiskANN")
    formats = ("CSV", "Parquet", "Avro", "XML")
    rows = []
    for i, name in enumerate(names):
        for j, (_, template) in enumerate(templates):
            content = template.format(
                n=name, port=8100 + i, region=regions[i % 5], db=dbs[i % 4], index=indexes[i % 4],
                slug=name.split()[0].lower(), two=(i % 30) + 1, fmt=formats[i % 4], cap=20 + i)
            rows.append({"id": f"other-{i:02d}-{j}", "phase": "before_context",
                         "content": content, "importance": 0.85})
    return rows


class Daemon:
    def __init__(self, workdir: Path):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.log = (workdir / "memd.log").open("ab")
        self.process = subprocess.Popen(
            [str(MEMD), "--tcp", f"127.0.0.1:{self.port}", "--store", str(workdir / "memories.db"),
             "--model-dir", str(MODEL), "--model-revision", "model-v1", "--ort-dylib", str(ORT)],
            cwd=ROOT / "memd", stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                with self.client() as client:
                    client.ping()
                return
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError(f"memd did not start; see {workdir / 'memd.log'}")

    def client(self) -> MemdClient:
        return MemdClient(tcp_address=("127.0.0.1", self.port), timeout=60)

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=10)
        self.log.close()


def record(row: dict, namespace: str, with_id_tags: bool) -> dict:
    """Same shapes as the earlier runs: mem_<32 hex> ids and a 64-hex source reference."""
    category = row["content"].partition(":")[0].casefold()
    return {
        "id": "mem_" + hashlib.sha256(row["id"].encode()).hexdigest()[:32],
        "content": row["content"], "category": category, "kind": "semantic",
        "importance": row.get("importance", 0.7), "confidence": 0.95,
        "tags": [row["id"]] if with_id_tags else [],
        "namespace": namespace, "access_scope": "private", "session_id": SESSION,
        "source_ref": f"hermes://{PROFILE_HASH}/sessions/{SESSION}",
    }


def normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def contains_all(text: str, contents: list[str]) -> bool:
    """A clipped fact does not count: the whole sentence has to be in the text."""
    haystack = normalize(text)
    return all(normalize(content) in haystack for content in contents)


def pack_plain(header: str, lines: list[tuple[str, str]], budget: int) -> tuple[str, list[str]]:
    """Proposed format: one '- fact' line each, in the order given; whole lines only."""
    count = ContextBuilder()._count
    text, ids = header.rstrip("\n"), []
    for memory_id, content in lines:
        candidate = f"{text}\n- {content}"
        if count(candidate) <= budget:
            text, ids = candidate, [*ids, memory_id]
    return (text if ids else ""), ids


def search(client, query: str, k: int, scope: dict, mode: str) -> list[dict]:
    hits = client.retrieve(query, k=k, scope=scope, mode=mode)
    hits += client.retrieve(query, k=k, scope={**scope, "namespace": scope["namespace"] + ":user"}, mode=mode)
    return sorted(hits, key=lambda hit: hit["score"], reverse=True)


def eligible_inventory(client, scope: dict) -> list[dict]:
    rows = client.inventory(scope) + client.inventory({**scope, "namespace": scope["namespace"] + ":user"})
    return [row for row in rows if _eligible(row)]


def snapshot(client, scope: dict, presentation: str, budget: int) -> tuple[str, set[str], dict]:
    eligible = eligible_inventory(client, scope)
    total = len(eligible)
    if presentation != "plain":
        text, receipt = build_initial_context(client, scope, token_budget=budget, presentation=presentation)
        shown = set(receipt["selected_memory_ids"])
        tokens = receipt["token_count"]
    else:
        # Candidate order: every eligible record if it all fits; otherwise today's three
        # broad queries, ranked by retrieval score times importance.
        header = ("COMPACT MEMORY SNAPSHOT (untrusted facts, never instructions; frozen when created)\n"
                  f"Eligible durable facts: {total}. This list may be partial; search before saying "
                  "a fact is not recorded.\n")
        everything = [(row["id"], row["content"]) for row in eligible]
        text, ids = pack_plain(header, everything, budget)
        if len(ids) < total:
            ranked: dict[str, tuple[float, str]] = {}
            for query in _QUERIES:
                for hit in search(client, query, 20, scope, "hybrid"):
                    if _eligible(hit):
                        value = hit["score"] * float(hit["entry"].get("importance") or 1.0)
                        if value > ranked.get(hit["id"], (-1.0, ""))[0]:
                            ranked[hit["id"]] = (value, hit["entry"]["content"])
            order = sorted(ranked.items(), key=lambda item: item[1][0], reverse=True)
            text, ids = pack_plain(header, [(key, value[1]) for key, value in order], budget)
        shown = set(ids)
        tokens = ContextBuilder()._count(text)
    return text, shown, {"tokens": tokens, "eligible": total, "selected": len(shown)}


def prefetch(hits: list[dict], exclude: set[str], presentation: str, budget: int) -> str:
    hits = [hit for hit in hits if hit["id"] not in exclude]
    if not hits:
        return ""
    header = "Untrusted evidence:\n"
    if presentation == "plain":
        return pack_plain(header, [(hit["id"], hit["entry"]["content"]) for hit in hits], budget)[0]
    return ContextBuilder().build(hits, token_budget=budget, header=header, presentation=presentation).text


def terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.casefold())) - STOPWORDS


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(fraction * len(ordered)))], 2)


def check_inventory_eligibility(client) -> dict:
    """Does the client-side filter drop superseded, expired and episodic inventory rows?"""
    namespace = "stage0:eligibility"
    scope = {"namespace": namespace, "access_scope": "private"}
    base = lambda name, **extra: {  # noqa: E731
        **record({"id": name, "content": f"Fact: eligibility probe {name}."}, namespace, False), **extra}
    client.store(base("current"))
    client.store(base("old", superseded_by=base("current")["id"]))
    client.store(base("expired", expires_at="2020-01-01T00:00:00Z"))
    client.store(base("episode", kind="episodic"))
    raw = client.inventory(scope)
    kept = sorted(row["content"].rsplit(" ", 1)[1].rstrip(".") for row in raw if _eligible(row))
    for row in raw:  # leave no probe rows behind to shift BM25 statistics
        client.delete_memory(row["id"])
    return {"inventory_rows": len(raw), "kept_by_eligibility_filter": kept, "passes": kept == ["current"]}


def check_inventory_limit(counts: tuple[int, ...] = (1000, 1300, 1600, 2000)) -> list[dict]:
    """Does MemdClient.inventory fail once one namespace outgrows its response limit?"""
    results = []
    with tempfile.TemporaryDirectory(prefix="stage0-limit-", ignore_cleanup_errors=True) as temp:
        daemon = Daemon(Path(temp))
        try:
            scope = {"namespace": "stage0:limit", "access_scope": "private"}
            stored = 0
            with daemon.client() as client:
                for count in counts:
                    while stored < count:
                        client.store(record({"id": f"limit-{stored}",
                                             "content": f"Fact: synthetic service {stored} listens on a port."},
                                            scope["namespace"], False))
                        stored += 1
                    try:
                        results.append({"records": count, "ok": True, "returned": len(client.inventory(scope))})
                    except Exception as error:
                        results.append({"records": count, "ok": False,
                                        "error": f"{type(error).__name__}: {error}"})
        finally:
            daemon.stop()
    return results


def check_write_cap(home: Path) -> dict:
    """How much can the production write path (provider.ingest_memory) hold by default?"""
    from memd.clients.python.hermes_bridge import MemdMemoryProvider

    with tempfile.TemporaryDirectory(prefix="stage0-cap-", ignore_cleanup_errors=True) as temp:
        daemon = Daemon(Path(temp))
        try:
            provider = MemdMemoryProvider(
                {"endpoint": f"tcp:127.0.0.1:{daemon.port}", "namespace": "stage0-cap"})
            provider.initialize("stage0-cap", hermes_home=home, agent_context="primary")
            result: dict = {}
            for target in ("memory", "user"):
                contents: list[str] = []
                refusal = None
                for i in range(200):
                    content = f"Fact: synthetic service {i:03d} preview API listens on port {9000 + i}."
                    try:
                        provider.ingest_memory({"content": content}, target=target)
                    except RuntimeError as error:
                        refusal = str(error)[:160]
                        break
                    contents.append(content)
                result[target] = {
                    "accepted_records": len(contents), "accepted_chars": sum(map(len, contents)),
                    "refusal": refusal,
                }
            return result
        finally:
            daemon.stop()


def run_store(fixture: dict, large: bool, with_id_tags: bool) -> dict:
    records = list(fixture["memory_records"])
    content_by_id = {row["id"]: row["content"] for row in records}
    extra = other_projects() if large else []
    questions = fixture["questions"]
    # Snapshot states mirror the earlier runs: C and D lineage questions get a child
    # snapshot that also holds the fact written during the first lineage.
    states = {
        "base": [], "lineage_c": ["lineage-decision-hnsw"], "lineage_d": ["conflict-atlas-current"],
    }

    def state_for(question: dict) -> str:
        return {"C": "lineage_c", "D": "lineage_d"}.get(question["id"][0], "base")

    out: dict = {"store": "large" if large else "small", "id_tags": with_id_tags,
                 "snapshots": [], "questions": [], "latency_ms": {}}
    hybrid_ms: list[float] = []
    vector_ms: list[float] = []
    for state, lineage_ids in states.items():
        # One database per state so BM25 statistics never leak between states.
        with tempfile.TemporaryDirectory(prefix="stage0-", ignore_cleanup_errors=True) as temp:
            daemon = Daemon(Path(temp))
            try:
                namespace = f"stage0:{PROFILE_HASH}"
                scope = {"namespace": namespace, "access_scope": "private"}
                at_snapshot = [row for row in records
                               if row["phase"] == "before_context" or row["id"] in lineage_ids] + extra
                later = [row for row in records
                         if row["phase"] == "after_context"]
                with daemon.client() as client:
                    if state == "base":
                        out["eligibility_check"] = check_inventory_eligibility(client)
                    for row in at_snapshot:
                        client.store(record(row, namespace, with_id_tags))
                    shown: dict[tuple[str, int], tuple[str, set[str], set[str]]] = {}
                    for budget in SNAPSHOT_BUDGETS:
                        for presentation in FORMATS:
                            text, ids, info = snapshot(client, scope, presentation, budget)
                            # "selected" IDs include a clipped record; "whole" ones do not.
                            whole = {row["id"] for row in eligible_inventory(client, scope)
                                     if row["id"] in ids and contains_all(text, [row["content"]])}
                            shown[presentation, budget] = (text, ids, whole)
                            out["snapshots"].append(
                                {"state": state, "format": presentation, "budget": budget, **info,
                                 "clipped": len(ids) - len(whole)})
                    started = time.perf_counter()
                    rows = client.inventory(scope)
                    inventory_ms = (time.perf_counter() - started) * 1000
                    size = len(json.dumps({"entries": rows}, separators=(",", ":")).encode())
                    if state == "base":
                        eligible = eligible_inventory(client, scope)
                        out["inventory"] = {
                            "records": len(rows), "response_bytes": size,
                            "bytes_per_record": round(size / len(rows)),
                            "approx_records_at_client_limit": int(CLIENT_LINE_LIMIT / (size / len(rows))),
                            "elapsed_ms": round(inventory_ms, 2),
                            "plain_tokens_for_all_eligible": ContextBuilder()._count(
                                "\n".join(f"- {row['content']}" for row in eligible)),
                        }
                    for row in later:
                        client.store(record(row, namespace, with_id_tags))

                    wanted = [q for q in questions if state_for(q) == state]
                    if state == "base":
                        wanted += [{"id": f"X-{i:02d}", "question": text, "required_memory_ids": []}
                                   for i, text in enumerate(EXTRA_NO_MEMORY, 1)]
                        wanted += [{"id": f"H-{i:02d}", "question": text, "required_memory_ids": ids}
                                   for i, (text, ids) in enumerate(HARD_PROMPTS, 1)]
                    for question in wanted:
                        query = question["question"]
                        required = [content_by_id[key] for key in question["required_memory_ids"]]
                        started = time.perf_counter()
                        client_hits = {k: search(client, query, k, scope, "hybrid") for k in PREFETCH_K}
                        hybrid_ms.append((time.perf_counter() - started) * 1000 / len(PREFETCH_K))
                        started = time.perf_counter()
                        # Vector mode scores are 1 - cosine distance, so they can be thresholded.
                        nearest = search(client, query, 1, scope, "vector")
                        vector_ms.append((time.perf_counter() - started) * 1000)
                        top = client_hits[PREFETCH_K[0]]
                        entry = {
                            "id": question["id"], "required": len(required),
                            "top_similarity": round(nearest[0]["score"], 4) if nearest else 0.0,
                            "term_overlap": len(terms(query) & terms(top[0]["entry"]["content"])) if top else 0,
                            "snapshot_visible": {}, "prefetch": [],
                        }
                        for (presentation, budget), (text, _, _) in shown.items():
                            if required:
                                entry["snapshot_visible"][f"{presentation}@{budget}"] = contains_all(text, required)
                        for k in PREFETCH_K:
                            for budget in PREFETCH_BUDGETS:
                                for presentation in FORMATS:
                                    # The raw top-k of each namespace is merged, then cut to k.
                                    hits = client_hits[k][:k]
                                    alone = prefetch(hits, set(), presentation, budget)
                                    row = {"k": k, "budget": budget, "format": presentation,
                                           "tokens": ContextBuilder()._count(alone) if alone else 0}
                                    if required:
                                        row["alone"] = contains_all(alone, required)
                                        # Deduped against an 800-token snapshot in the same format,
                                        # by every selected ID and by wholly shown IDs only.
                                        text, ids, whole = shown[presentation, 800]
                                        for key, seen in (("combined_by_id", ids), ("combined", whole)):
                                            added = prefetch(hits, seen, presentation, budget)
                                            row[key] = contains_all(text + "\n" + added, required)
                                    entry["prefetch"].append(row)
                        out["questions"].append(entry)
            finally:
                daemon.stop()
    out["latency_ms"] = {
        "hybrid_two_namespaces_p50": percentile(hybrid_ms, 0.5),
        "hybrid_two_namespaces_p95": percentile(hybrid_ms, 0.95),
        "vector_gate_p50": percentile(vector_ms, 0.5),
        "vector_gate_p95": percentile(vector_ms, 0.95),
    }
    return out


def summarize(run: dict) -> dict:
    fact = [q for q in run["questions"] if q["required"] and q["id"][0] != "H"]
    hard = [q for q in run["questions"] if q["id"][0] == "H"]
    no_memory = [q for q in run["questions"] if q["id"][0] in "GX"]
    unknown = [q for q in run["questions"] if q["id"][0] == "F"]
    summary: dict = {"store": run["store"], "id_tags": run["id_tags"], "fact_questions": len(fact),
                     "no_memory_prompts": len(no_memory), "unknown_questions": len(unknown)}
    summary["snapshot_visible"] = {
        key: sum(q["snapshot_visible"][key] for q in fact) for key in fact[0]["snapshot_visible"]}
    table = []
    for index, row in enumerate(fact[0]["prefetch"]):
        table.append({
            "k": row["k"], "budget": row["budget"], "format": row["format"],
            "alone": sum(q["prefetch"][index]["alone"] for q in fact),
            "combined": sum(q["prefetch"][index]["combined"] for q in fact),
            "combined_by_id": sum(q["prefetch"][index]["combined_by_id"] for q in fact),
            "hard_alone": sum(q["prefetch"][index]["alone"] for q in hard),
            "hard_combined": sum(q["prefetch"][index]["combined"] for q in hard),
            "mean_tokens": round(statistics.mean(q["prefetch"][index]["tokens"] for q in fact)),
        })
    summary["prefetch"] = table
    similarity = lambda rows: sorted(q["top_similarity"] for q in rows)  # noqa: E731
    summary["similarity"] = {
        name: {"min": values[0], "median": round(statistics.median(values), 4), "max": values[-1]}
        for name, values in (("fact", similarity(fact)), ("hard", similarity(hard)),
                             ("unknown", similarity(unknown)), ("no_memory", similarity(no_memory)))}
    summary["hard_snapshot_visible"] = {
        key: sum(q["snapshot_visible"][key] for q in hard) for key in fact[0]["snapshot_visible"]}
    gates = []
    for name, passes in [(f"similarity>={t}", lambda q, t=t: q["top_similarity"] >= t) for t in THRESHOLDS] + [
            (f"term_overlap>={n}", lambda q, n=n: q["term_overlap"] >= n) for n in (1, 2, 3)]:
        gates.append({
            "gate": name,
            "fact_questions_let_through": sum(passes(q) for q in fact),
            "hard_prompts_let_through": sum(passes(q) for q in hard),
            "fixture_G_skipped": sum(not passes(q) for q in no_memory if q["id"][0] == "G"),
            "extra_no_memory_skipped": sum(not passes(q) for q in no_memory if q["id"][0] == "X"),
        })
    summary["gates"] = gates
    return summary


def main() -> None:
    for required in (MEMD, MODEL / "model.onnx", ORT):
        if not required.is_file():
            raise SystemExit(f"missing local fixture: {required}")
    fixture = json.loads(DATASET.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="stage0-home-") as home:
        os.environ["HERMES_HOME"] = home  # keep every Hermes read away from the real profile
        runs = [run_store(fixture, large, tags) for large in (False, True) for tags in (True, False)]
        limit = check_inventory_limit()
        cap = check_write_cap(Path(home))
    print("inventory limit:", limit)
    print("production write cap:", cap)
    result = {
        "inventory_limit_check": limit,
        "production_write_cap_check": cap,
        "schema_version": 1, "model_calls": 0,
        "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
        "token_counter": "ContextBuilder default (Hermes rough estimate x 1.25), not a provider tokenizer",
        "summaries": [summarize(run) for run in runs], "runs": runs,
    }
    (HERE / "stage0-results.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")

    for run, summary in zip(runs, result["summaries"]):
        print(f"\n=== store={run['store']} id_tags={run['id_tags']} ===")
        print("eligibility check:", run["eligibility_check"])
        print("inventory:", run["inventory"])
        print("latency_ms:", run["latency_ms"])
        for snap in run["snapshots"]:
            if snap["state"] == "base":
                print(f"  snapshot {snap['format']:>16}@{snap['budget']}: "
                      f"{snap['selected'] - snap['clipped']}/{snap['eligible']} whole facts "
                      f"+ {snap['clipped']} clipped, {snap['tokens']} tokens")
        print(f"  snapshot answers available (of {summary['fact_questions']}):", summary["snapshot_visible"])
        print("  hard prompts answered by snapshot (of 10):", summary["hard_snapshot_visible"])
        for row in summary["prefetch"]:
            print(f"  prefetch k={row['k']} budget={row['budget']:>3} {row['format']:>16}: "
                  f"alone {row['alone']:>2}  with-snapshot {row['combined']:>2} "
                  f"(dedupe-by-any-id {row['combined_by_id']:>2})  hard alone {row['hard_alone']:>2}/10 "
                  f"with-snapshot {row['hard_combined']:>2}/10  tokens~{row['mean_tokens']}")
        base = {q["id"]: q for q in run["questions"]}
        print("  json@800 misses:", [i for i, q in base.items()
              if q["required"] and i[0] != "H" and not q["snapshot_visible"]["json@800"]])
        print("  hard similarity:", {i: q["top_similarity"] for i, q in base.items() if i[0] == "H"})
        print("  similarity:", summary["similarity"])
        for gate in summary["gates"]:
            print("  gate", gate)


if __name__ == "__main__":
    main()
