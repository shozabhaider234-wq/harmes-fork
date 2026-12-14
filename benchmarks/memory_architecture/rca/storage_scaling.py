"""Offline scalability of persistent storage: frozen layout (every semantic record standing) vs decoupled (a small standing tier, the rest retrievable).
Real memd daemon with the INT8 embedding model, records ingested through the daemon, no LLM calls.
Usage: python -m benchmarks.memory_architecture.rca.storage_scaling --sizes 100 1000 10000 [50000] --archs frozen decoupled --out <json>
Run with the fork venv python."""
import argparse, json, os, random, shutil, statistics as st, sys, tempfile, time
from pathlib import Path
import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

ap = argparse.ArgumentParser()
ap.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
ap.add_argument("--archs", nargs="+", default=["frozen", "decoupled"])
ap.add_argument("--queries", type=int, default=60)
ap.add_argument("--total-chars", type=int, default=0, help="diagnostic only: override semantic_storage_chars in the throwaway profile (production default stays 200000)")
ap.add_argument("--out", default=str(HERE / "storage_scaling.json"))
a = ap.parse_args()

from benchmarks.complete_architecture import common as C  # noqa: E402

PLACES = ["ca-central-1", "eu-west-2", "us-east-1", "ap-south-1", "eu-central-1", "us-west-2"]
STANDING = [f"Always follow house rule {i}: {t}." for i, t in enumerate(["answer in British English", "never deploy on Fridays", "tag every build with the team name", "keep replies under 8 lines",
            "use tabs in Go files", "prefer Rust for new daemons", "call the user Sam", "report times in UTC"])]


def record(ns, rid, content, tier):
    stamp = "2026-06-01T00:00:00Z"
    meta = {"tier": "retrievable"} if tier == "retrievable" else {}
    return {"id": rid, "content": content, "category": "fact", "tags": [], "search_text": "", "created_at": stamp, "updated_at": stamp, "kind": "semantic",
            "namespace": ns, "access_scope": "private", "agent_id": None, "metadata": meta}


def daemon_rss(home):
    tot = 0
    for p in psutil.process_iter(["name", "cmdline"]):
        if (p.info["name"] or "").lower() == "memd.exe" and str(home).lower() in " ".join(p.info["cmdline"] or []).lower():
            try: tot += p.memory_info().rss
            except psutil.Error: pass
    return tot / 2**20


def pct(xs, q): xs = sorted(xs); return xs[min(len(xs) - 1, int(q * len(xs)))]


def run(arch, n):
    os.environ["MA_DECOUPLED"] = "1" if arch == "decoupled" else "0"
    import importlib; importlib.reload(C)
    base = Path(tempfile.mkdtemp(prefix=f"scale-{arch}-{n}-"))
    home = base / "home"
    C.make_home("B", home)
    from hermes_constants import set_hermes_home_override
    set_hermes_home_override(home)
    os.environ["HERMES_HOME"] = str(home)
    from plugins.memory import load_memory_provider
    provider = load_memory_provider("hermes-memd")
    provider.initialize("scale", hermes_home=home)
    _, state, config, scope, _ = provider._binding()
    from memd.clients.python.hermes_bridge import MemdClient, endpoint_options
    rng = random.Random(7)
    svcs = [f"svc{i:05d}" for i in range(n)]
    ports = {s: 5000 + rng.randrange(4000) for s in svcs}
    regions = {s: rng.choice(PLACES) for s in svcs}
    stored = sum(len(x) for x in STANDING)
    t0 = time.time()
    with MemdClient(**endpoint_options(config["endpoint"])) as client:
        for i, text in enumerate(STANDING):
            client.store(record(scope["namespace"], f"std{i}", text, "standing"))
        for i, s in enumerate(svcs):
            tier = "standing" if arch == "frozen" else "retrievable"
            text_ = f"The ops notes record that {s} listens on port {ports[s]} and runs in {regions[s]}."
            stored += len(text_)
            client.store(record(scope["namespace"], f"m{i}", text_, tier))
        ingest_s = time.time() - t0
        db_files = list(Path(home).rglob("*.db"))
        db_bytes = sum(f.stat().st_size for f in db_files)
        # retrieval quality and latency: ask for a service's port in different words; the gold record is the one naming it
        targets = rng.sample(range(n), min(a.queries, n))
        lat, hit1, hit5, hit10, noise = [], 0, 0, 0, []
        for i in targets:
            q = f"which port is {svcs[i]} using and where is it deployed"
            t = time.perf_counter()
            hits = client.retrieve(q, k=10, scope=scope, mode="hybrid")
            lat.append((time.perf_counter() - t) * 1000)
            ids = [h["id"] for h in hits]
            hit1 += ids[:1] == [f"m{i}"]; hit5 += f"m{i}" in ids[:5]; hit10 += f"m{i}" in ids
            noise.append(sum(1 for h in hits[:5] if f"m{i}" != h["id"] and svcs[i] not in (h.get("entry") or {}).get("content", "")))
        # snapshot construction
        from memd.clients.python.initial_context import build_initial_context
        snap = []
        for _ in range(5):
            t = time.perf_counter()
            text, receipt = build_initial_context(client, scope, token_budget=1500, updates_delivered=True, memd_only=True)
            snap.append((time.perf_counter() - t) * 1000)
        # reviewer candidate retrieval and a mutation, through the native store
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    cand = []
    for i in targets[:10]:
        t = time.perf_counter()
        found = store.reconcile_candidates([f"{svcs[i]} now listens on port 9999"])
        cand.append((time.perf_counter() - t) * 1000)
    def mutations(cap, base_index):
        """Attempted/accepted/rejected counts per operation kind against the store as configured with total cap `cap` (0 = production default)."""
        if cap and arch == "decoupled":
            mj = home / "memd.json"
            cfg = json.loads(mj.read_text(encoding="utf-8"))
            cfg["semantic_storage_chars"] = cap
            mj.write_text(json.dumps(cfg), encoding="utf-8")
        st_ = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
        t_ = targets[base_index:base_index + 25]
        result, lat_ = {}, []

        def attempt(kind, ids, fn):
            ok, why = 0, set()
            for i in ids:
                t = time.perf_counter()
                r = fn(i)
                lat_.append((time.perf_counter() - t) * 1000)
                if r.get("success"):
                    ok += 1
                else:
                    why.add(str(r.get("error") or r.get("message") or r)[:120])
            result[kind] = {"attempted": len(ids), "accepted": ok, "rejected": len(ids) - ok, "reasons": sorted(why)}

        attempt("replace_same_size", t_[:10], lambda i: st_.replace("memory", svcs[i], f"The ops notes record that {svcs[i]} listens on port 9999 and runs in {regions[svcs[i]]}."))
        attempt("replace_longer", t_[10:15], lambda i: st_.replace("memory", svcs[i], f"The ops notes record that {svcs[i]} listens on port 9999 and runs in {regions[svcs[i]]}, owned by the platform team since 2024."))
        attempt("add_new", list(range(5)), lambda i: st_.add("memory", f"The ops notes record that svcnew{i:02d} listens on port 6{i:03d} and runs in us-east-1."))
        attempt("remove", t_[15:20], lambda i: st_.remove("memory", svcs[i]))
        return {"total_cap_chars": cap or "production default (200000)", "operations": result, "latency_ms_p50": round(st.median(lat_), 1)}

    mut_default = mutations(0, 0)
    mut_large = mutations(a.total_chars, 25) if a.total_chars else None
    mut = [mut_default["latency_ms_p50"]]
    mut_ok = sum(v["accepted"] for v in mut_default["operations"].values())
    rejected = []
    rem_ok = mut_default["operations"]["remove"]["accepted"]
    stored_chars = stored
    out = {"arch": arch, "records": n, "ingest_s": round(ingest_s, 1), "db_bytes": db_bytes, "daemon_rss_mb": round(daemon_rss(home), 1),
           "retrieve_ms_p50": round(st.median(lat), 1), "retrieve_ms_p95": round(pct(lat, .95), 1), "recall_at_1": round(hit1 / len(targets), 3), "recall_at_5": round(hit5 / len(targets), 3),
           "recall_at_10": round(hit10 / len(targets), 3), "irrelevant_in_top5": round(st.mean(noise), 2), "snapshot_ms_p50": round(st.median(snap), 1),
           "snapshot_tokens": receipt["token_count"], "snapshot_listed": receipt["selected_count"], "snapshot_complete": receipt["complete"], "snapshot_method": receipt["generation_method"],
           "snapshot_retrievable_count": receipt.get("retrievable_count"), "reviewer_candidates_ms_p50": round(st.median(cand), 1), "reviewer_candidates_returned": len(found),
           "mutation_at_production_cap": mut_default, "mutation_at_diagnostic_cap": mut_large, "stored_chars": stored_chars}
    print(json.dumps(out), flush=True)
    C.stop_memd(home)
    C.purge_credentials(home)
    shutil.rmtree(base, ignore_errors=True)
    return out


rows = []
for n in a.sizes:
    for arch in a.archs:
        rows.append(run(arch, n))
        Path(a.out).write_text(json.dumps(rows, indent=1), encoding="utf-8")
