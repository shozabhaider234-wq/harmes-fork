"""Check Codex OAuth availability in an isolated home without exposing tokens."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    args = parser.parse_args()
    os.environ["HERMES_HOME"] = str(args.home.resolve())
    os.environ["HERMES_RUNTIME_DIR"] = str(args.home.resolve() / "runtime")
    sys.path.insert(0, str(args.source_root.resolve()))

    from hermes_cli.auth_codex import resolve_codex_runtime_credentials

    credentials = resolve_codex_runtime_credentials(read_only=True)
    ready = bool(credentials.get("api_key"))
    print(json.dumps({"provider": "openai-codex", "read_only": True, "authenticated": ready}))
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
