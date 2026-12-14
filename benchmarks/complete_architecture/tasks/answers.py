"""Helpers for answer-based tasks. The agent writes its final answer (only the answer) to answer.txt in the workspace;
ground truth is recomputed by the task's own deterministic generator at scoring time and never stored in the workspace."""
from __future__ import annotations

import re
from pathlib import Path

from .base import Task, write_files

ANSWER_SUFFIX = ("\n\nWrite ONLY your final answer (no explanation, no units unless asked) to a file named answer.txt in the current directory, "
                 "and also state it in your reply.")


def norm_text(s: str) -> str:
    s = s.strip().strip("\"'`").casefold()
    s = re.sub(r"[\s]+", " ", s)
    return s.rstrip(".")


def _num(s: str):
    s = s.strip().replace(",", "").replace("$", "").replace("€", "").replace("%", "")
    m = re.fullmatch(r"[-+]?\d+(?:\.\d+)?", s)
    return float(s) if m else None


def compare(given: str, truth, kind: str, tol: float = 0.0) -> bool:
    if kind == "int":
        v = _num(given)
        return v is not None and abs(v - round(v)) < 1e-9 and int(round(v)) == int(truth)
    if kind == "num":
        v = _num(given)
        return v is not None and abs(v - float(truth)) <= tol + 1e-9
    if kind == "set":     # comma/semicolon separated items, order-insensitive
        a = sorted(norm_text(x) for x in re.split(r"[;,]", given) if x.strip())
        b = sorted(norm_text(x) for x in truth)
        return a == b
    return norm_text(given) == norm_text(str(truth))


def answer_task(*, id, category, difficulty, prompt, build, kind="text", tol=0.0, wrong=(), budget_s=900, capabilities="",
                prelude=(), meta=None) -> Task:
    """build(): -> (files: dict, truth). Must be deterministic. wrong: iterable of wrong answer strings used by validation."""
    def setup(ws: Path):
        files, _ = build()
        write_files(ws, files)

    def score(ws: Path):
        _, truth = build()
        p = ws / "answer.txt"
        if not p.exists():
            return False, "answer.txt missing"
        given = p.read_text(encoding="utf-8", errors="replace").strip()
        ok = compare(given, truth, kind, tol)
        return ok, f"given={given[:80]!r} (truth withheld)" if not ok else "match"

    def reference(ws: Path):
        _, truth = build()
        txt = ", ".join(map(str, truth)) if kind == "set" else (f"{float(truth):.2f}" if kind == "num" else str(truth))
        (ws / "answer.txt").write_text(txt, encoding="utf-8")

    wrongs = []
    for w in wrong:
        def f(ws, w=w):
            (ws / "answer.txt").write_text(str(w), encoding="utf-8")
        wrongs.append(f)

    def not_there(ws):
        pass
    wrongs.append(not_there)   # no answer at all
    return Task(id=id, category=category, difficulty=difficulty, prompt=prompt + ANSWER_SUFFIX, setup=setup, score=score,
                reference=reference, wrong=wrongs, budget_s=budget_s, capabilities=capabilities, prelude=list(prelude), meta=meta or {})
