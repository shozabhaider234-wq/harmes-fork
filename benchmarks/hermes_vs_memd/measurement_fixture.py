"""Synthetic-only process used by test_measurement_pipeline; never a benchmark agent."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    for name, dest in (("ready", "ready"), ("continue", "continue_file"), ("done", "done"),
                       ("finish", "finish"), ("receipt", "receipt")):
        parser.add_argument(f"--{name}", dest=dest, type=Path, required=True)
    args = parser.parse_args()
    block = bytearray(24 * 1024 * 1024)
    for offset in range(0, len(block), 4096):
        block[offset] = 1
    child_code = "import time; b=bytearray(8*1024*1024); [b.__setitem__(i,1) for i in range(0,len(b),4096)]; time.sleep(60)"
    child = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        args.ready.touch()
        while not args.continue_file.exists():
            time.sleep(0.01)
        time.sleep(0.3)
        args.receipt.write_text(json.dumps({
            "synthetic": True,
            "worker_receipt_flushed": True,
            "synthetic_fixture_complete": True,
            "usage_receipt": {"usage_available": True, "synthetic_usage_metadata": {
                "input_tokens": 120, "cached_input_tokens": 20, "output_tokens": 8,
                "reasoning_tokens": None, "total_tokens": 128,
            }},
        }), encoding="utf-8")
        args.done.touch()
        while not args.finish.exists():
            time.sleep(0.01)
    finally:
        child.terminate()
        child.wait(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
