"""Move capacity-overflow proposals into retrievable memory (decoupled storage), leaving genuine approval requests alone.

A proposal is capacity overflow only if the background review parked it with the "memory full:" summary because standing memory had no room:
  <HERMES_HOME>/pending/memory/*.json  with  origin == background_review, summary starting "memory full:", payload.action == add.
Everything else (write approvals, replace/remove proposals, anything the user was asked about) is never touched.

  python migrate_overflow.py                       dry run: list what would move
  python migrate_overflow.py --apply               back up pending/ to pending.backup-<stamp>/, store the overflow as retrievable memory,
                                                   move each migrated proposal to pending/migrated/, write migrate-ledger-<stamp>.json
  python migrate_overflow.py --rollback LEDGER     remove the memories the ledger created and put the proposals back

Run with the profile's Hermes environment and `decoupled_storage: true` in memd.json. Existing standing records, IDs and history are unchanged.
"""
import argparse, json, shutil, time
from pathlib import Path


def candidates(pending: Path):
    for path in sorted(pending.glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        payload = item.get("payload") or {}
        if (item.get("origin") == "background_review" and str(item.get("summary", "")).startswith("memory full:")
                and payload.get("action") == "add" and payload.get("target") in ("memory", "user") and payload.get("content")):
            yield path, item


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--rollback")
    a = ap.parse_args()
    from hermes_constants import get_hermes_home
    from plugins.memory import load_memory_provider
    home = Path(get_hermes_home())
    pending = home / "pending" / "memory"
    if a.rollback:
        ledger = json.loads(Path(a.rollback).read_text(encoding="utf-8"))
        provider = load_memory_provider("hermes-memd")
        provider.initialize("migrate", hermes_home=home)
        store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
        for entry in ledger["migrated"]:
            store.remove(entry["target"], entry["content"])
            moved = home / "pending" / "migrated" / entry["file"]
            if moved.exists():
                shutil.move(str(moved), str(pending / entry["file"]))
        print(f"rolled back {len(ledger['migrated'])} memories")
        return
    found = list(candidates(pending)) if pending.is_dir() else []
    total = len(list(pending.glob("*.json"))) if pending.is_dir() else 0
    print(f"{len(found)} of {total} pending memory proposals are capacity overflow; the other {total - len(found)} stay as they are.")
    if not a.apply:
        for _, item in found[:20]:
            print("  would store as retrievable:", item["payload"]["content"][:100])
        return
    from tools.memory_tool_store import _scan_memory_content
    provider = load_memory_provider("hermes-memd")
    provider.initialize("migrate", hermes_home=home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    if not store.tiered:
        raise SystemExit("decoupled_storage is not enabled in memd.json; nothing was changed")
    stamp = time.strftime("%Y%m%dT%H%M%S")
    shutil.copytree(pending, home / "pending" / f"memory.backup-{stamp}")
    (home / "pending" / "migrated").mkdir(exist_ok=True)
    migrated, skipped = [], 0
    for path, item in found:
        payload = item["payload"]
        if _scan_memory_content(payload["content"]):
            skipped += 1
            continue
        writes = [{"action": "add", "target": payload["target"], "kind": "semantic", "content": payload["content"],
                   "metadata": {"write_origin": "background_review", "migrated_from": "pending-overflow", "tier": "retrievable",
                                "proposal_id": item.get("id", "")}}]
        with store.write_context({"write_origin": "background_review"}):
            status = store.reconcile_apply(payload["target"], writes, f"migrate-{item.get('id', path.stem)}")[0]
        if status in ("committed", "unchanged", "replayed", "duplicate"):
            shutil.move(str(path), str(home / "pending" / "migrated" / path.name))
            migrated.append({"file": path.name, "target": payload["target"], "content": payload["content"], "status": status})
        else:
            skipped += 1
    ledger = home / f"migrate-ledger-{stamp}.json"
    ledger.write_text(json.dumps({"migrated": migrated, "skipped": skipped}, indent=1), encoding="utf-8")
    print(f"migrated {len(migrated)}, left {skipped}; ledger {ledger}; backup pending/memory.backup-{stamp}")


if __name__ == "__main__":
    main()
