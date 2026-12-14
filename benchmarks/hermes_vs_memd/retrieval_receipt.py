"""Safe aggregation of per-namespace memd retrieval metadata."""


def aggregate_retrieval(receipt: dict, scope_kind: str, hits: list[dict], source_id: str | None) -> list[str]:
    benchmark_ids = []
    id_map = receipt.setdefault("memory_id_to_benchmark_id", {})
    for hit in hits:
        entry = hit.get("entry") if isinstance(hit.get("entry"), dict) else hit
        metadata = hit.get("metadata") or entry.get("metadata") or {}
        benchmark_id = metadata.get("benchmark_id")
        if isinstance(benchmark_id, str) and benchmark_id.startswith("pilot-"):
            benchmark_ids.append(benchmark_id)
            memory_id = hit.get("id") or entry.get("id")
            if memory_id is not None:
                id_map[str(memory_id)] = benchmark_id
    counts = receipt.setdefault("retrieved_count_by_scope", {})
    counts[scope_kind] = counts.get(scope_kind, 0) + len(hits)
    receipt["retrieval_rpc_count"] = receipt.get("retrieval_rpc_count", 0) + 1
    receipt["retrieved_record_count"] = receipt.get("retrieved_record_count", 0) + len(hits)
    receipt.setdefault("retrieved_memory_ids", []).extend(benchmark_ids)
    receipt["memd_retrieval_completed"] = True
    if source_id:
        receipt["expected_record_retrieved"] = receipt.get("expected_record_retrieved", False) or source_id in benchmark_ids
    return benchmark_ids
