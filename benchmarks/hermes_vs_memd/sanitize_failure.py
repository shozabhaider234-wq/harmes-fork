"""Extract a minimal, redacted diagnostic from the first live B warm-up."""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "results" / "raw" / "real-pilot-20261117T161953Z-a7a68ac0" / "warmup-summary.json"
OUTPUT = HERE / "results" / "raw" / "sanitized-b-failure-diagnostic.json"


def redact(message: str) -> str:
    message = re.sub(r"(?i)bearer\s+\S+", "Bearer [REDACTED]", message)
    message = re.sub(r"(?i)(sk-[A-Za-z0-9_-]{12,}|eyJ[A-Za-z0-9_.-]{16,})", "[REDACTED]", message)
    message = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", message)
    message = re.sub(r"[A-Za-z]:\\[^\s:'\"]+", "[LOCAL_PATH]", message)
    message = re.sub(r"(?<=['\"])[^'\"]{8,}(?=['\"])", "[REDACTED]", message)
    message = re.sub(r"\b\d{8,}\b", "[REDACTED_NUMBER]", message)
    return message[:240]


def main() -> int:
    rows = json.loads(SOURCE.read_text(encoding="utf-8"))
    row = next(item for item in rows if item.get("system") == "B")
    # Raw streams are held only in local process memory and never emitted or persisted.
    raw = "\n".join((str(row.get("stderr") or ""), str(row.get("raw_worker_stdout") or "")))
    frames = []
    for filename, line, function in re.findall(r'File "([^"]+)", line (\d+), in ([^\r\n]+)', raw):
        frames.append({"file": Path(filename.replace("\\", "/")).name,
                       "line": int(line), "function": function.strip()[:80]})
    exception_class = None
    sanitized_message = None
    for match in re.finditer(r"(?m)^([A-Za-z_][\w.]*(?:Error|Exception|Failure|Exit))(?::\s*(.*))?$", raw):
        exception_class = match.group(1).split(".")[-1]
        sanitized_message = redact(match.group(2) or "")
    missing = sorted(set(re.findall(r"(?i)(?:No module named|cannot import name)\s+['\"]?([A-Za-z0-9_.-]+)", raw)))
    missing += sorted(set(re.findall(r"(?i)([A-Za-z0-9_.-]+\.dll)\s*(?:was not found|could not be loaded|is missing)", raw)))
    frame_text = " ".join(f["file"] + " " + f["function"] for f in frames).casefold()
    message_text = raw.casefold()
    if any(x in frame_text or x in message_text for x in ("model", "provider request", "responses")):
        stage = "model invocation"
    elif any(x in frame_text or x in message_text for x in ("retrieve", "recall", "memd_memory")):
        stage = "memory retrieval"
    elif any(x in frame_text or x in message_text for x in ("initialize", "memory_provider", "register")):
        stage = "provider initialization"
    elif any(x in frame_text or x in message_text for x in ("memd", "daemon", "named_pipe", "onnx")):
        stage = "daemon startup"
    elif any(x in frame_text or x in message_text for x in ("config", "yaml", "profile")):
        stage = "configuration"
    else:
        stage = "worker startup (stage not identified)"
    report = {"system": "B", "worker_exit_status": row.get("exit_code"),
              "exception_class": exception_class,
              "sanitized_error_message": sanitized_message,
              "traceback_frames": frames,
              "missing_dependencies_or_dlls": sorted(set(missing)),
              "failure_stage": stage,
              "redactions_applied": ["OAuth/token patterns", "email addresses", "local absolute paths",
                                     "long quoted values", "long numeric identifiers"],
              "raw_stdout_stderr_emitted_or_saved": False}
    OUTPUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
