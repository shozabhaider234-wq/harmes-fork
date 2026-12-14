"""The extraction benchmark counts each stored record once: a bundle cannot stand for several facts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks" / "remaining_experiments"))


def _record(text):
    return {"content": text, "target": "memory", "kind": "semantic"}


def test_each_record_is_credited_once_and_noise_lowers_precision():
    import extract_bench as bench
    conv = bench.CONVERSATIONS["E"]
    bundle = [_record("The contractor is Brightline Builders and the cabinets are white oak.")]
    atomic = [_record("The contractor is Brightline Builders."), _record("The cabinets are white oak.")]
    one, two = bench.score(conv, bundle), bench.score(conv, atomic)
    assert one["recalled"] == two["recalled"] == 2
    assert one["recalled_distinct"] == 1 < two["recalled_distinct"] and one["bundles"] == 1 and two["bundles"] == 0

    noisy = bench.score(conv, atomic + [
        _record("The contractor is Brightline Builders."),  # near-copy
        _record("Quartz counters would be nice."),          # only an idea
        _record("The renovation budget is 18,000 dollars."),  # outdated
        _record("Counters are usually 36 inches high."),      # irrelevant
    ])
    assert noisy["records"] == 6 and noisy["useful_records"] == 2
    assert (noisy["copies"], noisy["stale_records"], noisy["irrelevant"]) == (1, 1, 2)
