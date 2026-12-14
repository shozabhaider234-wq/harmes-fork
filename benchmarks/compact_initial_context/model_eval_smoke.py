"""One-call Hermes smoke check for the requested Codex OAuth route.

Credentials may be adopted from the existing Codex CLI OAuth store into a disposable Hermes
home. The temporary home is removed on exit, and credential values are never printed or saved
to benchmark artifacts.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile


ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / "benchmarks" / "hermes_vs_memd" / "envs" / "fork-py3140" / "Scripts" / "python.exe"
RESULT = ROOT / "benchmarks" / "compact_initial_context" / "results" / "model-recall-smoke-latest.json"


def _emit(result: dict, result_path: Path = RESULT) -> None:
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RESULT)
    result_path = parser.parse_args().output
    if not PYTHON.is_file():
        _emit({"status": "blocked", "reason": "benchmark Python environment unavailable"}, result_path)
        return 2

    with tempfile.TemporaryDirectory(prefix="hermes-model-recall-smoke-") as tmp:
        home = Path(tmp)
        os.environ["HERMES_HOME"] = str(home)
        os.environ["HERMES_RUNTIME_DIR"] = str(home / "runtime")
        (home / "runtime").mkdir()

        # Resolve only the configured Codex OAuth route. The actual token remains in memory and
        # is neither serialized nor printed; the source credential store is read-only.
        from hermes_cli.auth_codex import resolve_codex_runtime_credentials

        try:
            credential = resolve_codex_runtime_credentials()
        except Exception:
            from hermes_cli.auth_codex import _import_codex_cli_tokens

            imported = _import_codex_cli_tokens()
            if not imported:
                _emit({"status": "blocked", "reason": "Hermes and Codex CLI OAuth unavailable",
                       "provider": "openai-codex", "model": "gpt-6-luna",
                       "codex_cli_oauth_importable": False}, result_path)
                return 2
            # The user requested the existing Codex OAuth. Import its read-only source into
            # this disposable Hermes home only; the temporary directory removes this copy.
            from hermes_cli.auth import _save_codex_tokens

            _save_codex_tokens(imported)
            credential = resolve_codex_runtime_credentials()
        auth_source = credential.get("source")
        if not credential.get("api_key"):
            _emit({"status": "blocked", "reason": "Codex OAuth not authenticated",
                   "provider": "openai-codex", "model": "gpt-6-luna"}, result_path)
            return 2

        from hermes_cli.oneshot import run_oneshot

        usage_path = home / "smoke-usage.json"
        answer_out = io.StringIO()
        with contextlib.redirect_stdout(answer_out):
            code = run_oneshot(
                "Reply with exactly this token and no other text: HARMES_MODEL_SMOKE_OK",
                model="gpt-6-luna", provider="openai-codex", toolsets=["terminal"],
                usage_file=str(usage_path), reasoning="low",
            )
        try:
            usage = json.loads(usage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            usage = {}
        result = {
            "status": "pass" if code == 0 and usage.get("completed") else "failed",
            "requested_provider": "openai-codex", "requested_model": "gpt-6-luna",
            "provider": usage.get("provider"), "model": usage.get("model"),
            "auth_source": auth_source, "return_code": code,
            "answer": answer_out.getvalue().strip(),
            "api_calls": usage.get("api_calls"), "input_tokens": usage.get("input_tokens"),
            "cache_read_tokens": usage.get("cache_read_tokens"),
            "output_tokens": usage.get("output_tokens"), "total_tokens": usage.get("total_tokens"),
            "completed": usage.get("completed"), "usage": usage,
        }
        _emit(result, result_path)
        return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
