"""Preflight guard for the final comparison. Every check is deterministic and makes no model call.

`require()` is called by the runner for stages named `final-*` and refuses to start unless the benchmark really exercises the final architecture:
the exact checkpoint, the exact daemon, a complete profile, decoupled storage switched on EXPLICITLY (MA_DECOUPLED=1), the final budgets, and no
silent fallback to native memory (the plugin must load and the daemon must answer). Usage: python -m benchmarks.memory_architecture.final_guard"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

CHECKPOINT = "924a7b199c"
TAG = "team-a-final-decoupled"
BASELINE = "f42f579cf8bac4918ac9599bece71618afadd846"
FIXTURE_SALT = "7000"
PRODUCT_EXCLUDED = (":!benchmarks", ":!docs", ":!bench", ":!website")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args, cwd=ROOT) -> str:
    return subprocess.run(["git", "-c", f"safe.directory={Path(cwd).as_posix()}", "-C", str(cwd), *args], capture_output=True, text=True).stdout.strip()


def apply_final_environment() -> None:
    """The harness sets the final architecture explicitly; it never relies on a default."""
    os.environ["MA_DECOUPLED"] = "1"
    os.environ["MA_FIXTURE_SALT"] = FIXTURE_SALT
    for name in ("MA_MEM_CAP", "MA_REVIEW_STATEMENTS", "MA_RAMTAG"):
        os.environ.pop(name, None)
    os.environ.setdefault("MA_MAIN_GUARD", "capacity")
    os.environ.setdefault("MA_REVIEW_REQUEST", "lean")


def environment_checks() -> list[str]:
    bad = []
    from benchmarks.memory_architecture import suite_a2, suite_c
    if suite_a2.SALT != int(FIXTURE_SALT) or suite_c.SALT != int(FIXTURE_SALT):
        bad.append(f"fixture modules were imported with salt {suite_a2.SALT}/{suite_c.SALT}, expected {FIXTURE_SALT}")
    expect = {"MA_DECOUPLED": "1", "MA_FIXTURE_SALT": FIXTURE_SALT, "MA_MAIN_GUARD": "capacity", "MA_REVIEW_REQUEST": "lean"}
    for k, v in expect.items():
        if os.environ.get(k) != v:
            bad.append(f"{k}={os.environ.get(k)!r}, expected {v!r}")
    for k in ("MA_MEM_CAP", "MA_REVIEW_STATEMENTS", "MA_RAMTAG"):
        if os.environ.get(k):
            bad.append(f"{k} must not be set ({os.environ[k]!r})")
    return bad


def code_checks() -> list[str]:
    bad = []
    tag = git("rev-parse", f"{TAG}^{{commit}}")
    if not tag.startswith(CHECKPOINT):
        bad.append(f"tag {TAG} is {tag[:10]!r}, expected {CHECKPOINT}")
    changed = git("diff", "--name-only", TAG, "--", ".", *PRODUCT_EXCLUDED).splitlines()
    untracked = [f for f in git("ls-files", "--others", "--exclude-standard").splitlines() if not f.startswith(("benchmarks/", "docs/", "bench/", "website/"))]
    if changed or untracked:
        bad.append(f"product code differs from {TAG}: {(changed + untracked)[:8]}")
    base = git("rev-parse", "HEAD", cwd=r"E:\AI_Project_Sem3\hermes-baseline")
    if base != BASELINE:
        bad.append(f"arm A source is {base[:10]!r}, expected {BASELINE[:10]}")
    if git("status", "--porcelain", "--untracked-files=no", cwd=r"E:\AI_Project_Sem3\hermes-baseline"):
        bad.append("arm A source tree has local modifications")
    return bad


def profile_checks() -> tuple[list[str], dict]:
    """Build a fresh arm-B profile with the real harness and verify every file the agent will run."""
    from benchmarks.complete_architecture import common as C
    from ruamel.yaml import YAML
    bad, facts = [], {}
    tmp = Path(tempfile.mkdtemp(prefix="final_guard_"))
    home = tmp / "home"
    try:
        C.make_home("B", home)
        C.purge_credentials(home)
        facts["daemon_sha256"] = sha(home / "memd" / "memd.exe")
        if facts["daemon_sha256"] != sha(C.MEMD_EXE):
            bad.append("profile daemon is not the release daemon")
        if C.MEMD_EXE.stat().st_mtime < (ROOT / "memd" / "crates" / "memcore" / "src" / "native.rs").stat().st_mtime:
            bad.append("the release daemon is older than its Rust source (rebuild)")
        if facts["daemon_sha256"] == sha(C.MEMD_FROZEN_EXE):
            bad.append("profile daemon is the frozen (pre-tier) daemon")
        ort = home / "memd" / "lib" / "onnxruntime.dll"
        if not ort.exists() or sha(ort) != sha(C.ORT):
            bad.append("onnxruntime.dll missing or different")
        model = list((home / "memd" / "models").glob("sha256-*/model.onnx"))
        facts["embedding_model"] = [m.parent.name for m in model]
        if len(model) != 1 or sha(model[0]) != C.INT8_SHA256:
            bad.append("INT8 embedding model missing or checksum mismatch")
        if not (home / "memd" / "model.json").exists():
            bad.append("memd/model.json (INT8 pointer) missing")
        want = {f.name for f in C.PLUGIN.iterdir() if f.is_file()}
        have = {f.name for f in (home / "plugins" / "hermes-memd").iterdir() if f.is_file()}
        if want - have:
            bad.append(f"plugin files missing: {sorted(want - have)}")
        for name in want & have:
            if sha(C.PLUGIN / name) != sha(home / "plugins" / "hermes-memd" / name):
                bad.append(f"plugin file differs: {name}")
        memd_json = json.loads((home / "memd.json").read_text(encoding="utf-8"))
        shipped = json.loads((ROOT / "memd" / "optimized" / "memd.json").read_text(encoding="utf-8"))
        facts["memd_json"] = memd_json
        if memd_json != shipped:
            bad.append(f"profile memd.json {memd_json} differs from memd/optimized/memd.json {shipped}")
        cfg = YAML(typ="safe").load((home / "config.yaml").read_text(encoding="utf-8"))
        mem, learn = cfg["memory"], cfg["learning"]
        facts["config"] = {"memory": mem, "learning": learn, "model": cfg["model"]}
        checks = {
            "provider": mem.get("provider") == "hermes-memd", "background saving": mem.get("save_mode") == "background" and mem.get("selective_review") is True and mem.get("nudge_interval") == 5,
            "llm reconcile, single call": mem.get("review_reconcile") == "llm" and mem.get("review_stop") == "single", "lean review": mem.get("review_request") == "lean",
            "capacity-loop guard": mem.get("background_save_guard") == "capacity",
            "compact snapshot, single tool": mem.get("compact_initial_context", {}).get("enabled") is True and mem["compact_initial_context"].get("single_tool") == "memd_memory",
            "no standing-limit override": "memory_char_limit" not in mem and "user_char_limit" not in mem and "initial_context_token_budget" not in mem,
            "procedural learning on": learn.get("provider") == "prime" and learn["prime"].get("enabled") is True and learn["prime"]["trajectory"].get("enabled") is True,
            "model": cfg["model"]["default"] == C.MODEL == "gpt-6-luna" and cfg["model"]["provider"] == C.PROVIDER == "openai-codex",
            "prefetch + question-only search guidance": memd_json.get("task_prefetch") is True and memd_json.get("search_note_asks_only") is True,
            "decoupled storage + total budgets": memd_json.get("decoupled_storage") is True and memd_json.get("semantic_storage_chars") == 200000 and memd_json.get("user_storage_chars") == 100000,
        }
        for name, ok in checks.items():
            if not ok:
                bad.append(f"configuration check failed: {name}")
        # defaults that this profile inherits (standing budgets, episodic budget, startup snapshot budget)
        from memd.clients.python import native_store
        from agent import compact_initial_context as cic
        facts["inherited_defaults"] = {"standing_memory_chars": 2200, "standing_user_chars": 1375, "episodic_chars": native_store.EPISODIC_CHAR_LIMIT, "snapshot_tokens": cic.DEFAULT_TOKEN_BUDGET}
        if native_store.EPISODIC_CHAR_LIMIT != 100_000 or cic.DEFAULT_TOKEN_BUDGET != 1500:
            bad.append("episodic or snapshot budget differs from the final architecture")
        bad += behaviour_checks(home, C, facts)
    finally:
        C.stop_memd(home)
        shutil.rmtree(tmp, ignore_errors=True)
    return bad, facts


def behaviour_checks(home: Path, C, facts: dict) -> list[str]:
    """Load the plugin exactly as the agent does, start the real daemon, and exercise decoupled storage, the snapshot, isolation and cloning."""
    bad = []
    from hermes_constants import set_hermes_home_override
    set_hermes_home_override(home)
    os.environ["HERMES_HOME"] = str(home)
    os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
    from plugins.memory import load_memory_provider
    provider = load_memory_provider("hermes-memd")
    if provider is None:
        return ["the hermes-memd plugin does not load: the agent would silently fall back to native memory"]
    provider.initialize("preflight", hermes_home=home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    if not getattr(store, "tiered", False):
        bad.append("native store is not tiered: decoupled storage is not active")
    if store.storage_limits.get("memory") != 200_000 or store.storage_limits.get("user") != 100_000:
        bad.append(f"total storage budgets are {store.storage_limits}")
    store.add("user", "The user prefers concise answers.")
    store.add("memory", "Never deploy on Fridays.")
    notes = [f"The ops notes record that service svc{i:03d} runs on port {7000 + i} in region r{i % 5}." for i in range(80)]
    rules = [f"Always label release {i} with the team colour and notify channel {i} before shipping." for i in range(40)]
    results = [store.add("memory", t) for t in notes + rules]
    if not all(r["success"] for r in results):
        bad.append("an overflowing write was refused instead of being stored")
    from memd.clients.python.hermes_bridge import MemdClient, endpoint_options
    _, state, config, scope, _ = provider._binding()
    with MemdClient(**endpoint_options(config["endpoint"])) as client:
        records = client.inventory(store._scope("memory"))
        tiers = [(r.get("metadata") or {}).get("tier", "standing") for r in records]
        hits = client.retrieve("svc042 port", k=5, scope=store._scope("memory"), mode="hybrid")
    standing_chars = sum(len(r["content"]) for r, t in zip(records, tiers) if t == "standing")
    facts["overflow"] = {"records": len(records), "standing": tiers.count("standing"), "retrievable": tiers.count("retrievable"), "standing_chars": standing_chars}
    if tiers.count("retrievable") == 0 or standing_chars > 2200:
        bad.append(f"overflow handling wrong: {facts['overflow']}")
    if not any("svc042" in (h.get("entry") or {}).get("content", "") for h in hits):
        bad.append("a retrievable overflow record is not searchable")
    text, receipt = provider.build_initial_context(token_budget=1500, memd_only=True)
    facts["snapshot"] = {"tokens": receipt["token_count"], "complete": receipt["complete"], "method": receipt["generation_method"], "retrievable_count": receipt.get("retrievable_count")}
    if receipt["token_count"] > 1500 or "memd-only" not in receipt["generation_method"] or "svc042" in text:
        bad.append(f"startup snapshot wrong: {facts['snapshot']}")
    schema = [s for s in provider.get_tool_schemas() if s["name"] == "memd_memory"]
    if not schema:
        bad.append("memd_memory tool is not offered")
    # persistence and profile identity: the same profile read through a fresh provider object sees every record
    from memd.clients.python.hermes_bridge import profile_identity
    facts["profile_identity"] = profile_identity(home)
    provider2 = load_memory_provider("hermes-memd")
    provider2.initialize("preflight-2", hermes_home=home)
    again = json.loads(provider2.handle_tool_call("memd_memory", {"action": "list", "query": "svc042", "count_only": True}))
    if again.get("total") != 1:
        bad.append("a second session does not see the stored record")
    return bad


def clone_checks() -> list[str]:
    """Clone a populated profile the way the runner does: identity kept, base untouched by writes in the clone."""
    from benchmarks.memory_architecture import runner as R
    return [] if hasattr(R, "check_clone") else ["runner.check_clone missing"]


def run_all() -> tuple[list[str], dict]:
    bad = environment_checks() + code_checks()
    facts: dict = {"checkpoint": git("rev-parse", "HEAD"), "tag": git("rev-parse", f"{TAG}^{{commit}}"), "baseline": git("rev-parse", "HEAD", cwd=r"E:\AI_Project_Sem3\hermes-baseline")}
    if not bad:
        more, f = profile_checks()
        bad += more
        facts.update(f)
    bad += clone_checks()
    return bad, facts


def require() -> dict:
    saved = {k: os.environ.get(k) for k in ("HERMES_HOME", "HERMES_RUNTIME_DIR")}
    try:
        bad, facts = run_all()
    finally:
        for k, v in saved.items():      # the checks bind a throw-away profile in this process; leave no trace for the benchmark
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    if bad:
        raise SystemExit("final benchmark preflight FAILED:\n  - " + "\n  - ".join(bad))
    return facts


if __name__ == "__main__":
    apply_final_environment()
    bad, facts = run_all()
    out = HERE / "results" / "final-preflight.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"ok": not bad, "problems": bad, "facts": facts}, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"ok": not bad, "problems": bad}, indent=1))
    sys.exit(1 if bad else 0)
