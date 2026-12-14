"""Task model. A task = fixture + prompt + deterministic scorer + reference solution (+ wrong variants for validation).

Hidden tests / ground truth live only in this package (never copied into the agent workspace). Scoring runs in a
throw-away COPY of the workspace; hidden files and the original visible tests are (re)written into the copy, so an
agent that edits or deletes tests cannot influence the verdict.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[3]
PY = sys.executable
GPP = shutil.which("g++") or "g++"
RUSTC = shutil.which("rustc") or "rustc"
NODE = shutil.which("node") or "node"
GXX_FLAGS = ["-std=c++14", "-O2"]
RUST_TOOLCHAIN = "1.92.0-i686-pc-windows-gnu"


@dataclass
class Task:
    id: str
    category: str                  # polyglot | swe | gaia | terminal | longcot | oolong | wf-*
    difficulty: str                # medium | hard
    prompt: str
    setup: Callable[[Path], None]
    score: Callable[[Path], tuple]  # (ok: bool, detail: str)
    reference: Callable[[Path], None]
    wrong: list = field(default_factory=list)       # callables applying plausible-but-wrong solutions
    budget_s: int = 900
    capabilities: str = ""
    track: str = "independent"
    prelude: list = field(default_factory=list)      # earlier-session prompts (cross-session tasks); each runs in a NEW session
    service: Optional[Callable] = None               # factory -> object with .port/.stop() for local HTTP fixtures
    feedback: str = ""                               # standardized corrective message used by continual workflows
    cleanup_note: str = "workspace is a fresh temp dir; deleted after scoring"
    meta: dict = field(default_factory=dict)


def write_files(root: Path, files: dict) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8", newline="\n")


def run(cmd, cwd, timeout=120, stdin=None, env=None):
    e = os.environ.copy()
    e.setdefault("RUSTUP_TOOLCHAIN", RUST_TOOLCHAIN)
    e.update(env or {})
    cmd = list(cmd)
    if cmd and not os.path.isabs(cmd[0]) and (Path(cwd) / cmd[0]).exists():
        cmd[0] = str(Path(cwd) / cmd[0])
    try:
        r = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=e)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"
    except FileNotFoundError as exc:
        return 127, f"missing tool: {exc}"


def scoring_copy(ws: Path) -> Path:
    dst = Path(tempfile.mkdtemp(prefix="cxscore_"))
    shutil.copytree(ws, dst / "w", ignore=shutil.ignore_patterns("__pycache__", "target", ".git", "node_modules", "*.exe", "*.o"))
    return dst / "w"


def cleanup_copy(copy: Path) -> None:
    shutil.rmtree(copy.parent, ignore_errors=True)


def code_task(*, id, category, difficulty, prompt, starter, reference, hidden, commands, mutations=(), restore=(),
              budget_s=900, capabilities="", ok_marker="ALL PASSED", extra_wrong=()) -> Task:
    """Generic file-based coding task.

    starter/reference/hidden: {relpath: text}. commands: list of (argv list, timeout) run inside the scoring copy
    (compile steps first, then the test run). Success = every command rc==0 and the last output contains ok_marker.
    mutations: [(relpath, old, new)] applied on top of the reference to build wrong variants (each must fail scoring).
    restore: starter paths re-written before scoring (visible regression tests the agent must not tamper with).
    """
    def setup(ws: Path):
        write_files(ws, starter)

    def apply_reference(ws: Path):
        write_files(ws, reference)

    def score(ws: Path):
        c = scoring_copy(ws)
        try:
            write_files(c, {k: starter[k] for k in restore})
            write_files(c, hidden)
            out = ""
            for argv, to in commands:
                rc, out = run([a.format(py=PY, gpp=GPP, rustc=RUSTC, node=NODE) for a in argv], c, timeout=to)
                if rc != 0:
                    return False, f"rc={rc}: {out[-600:]}"
            return (ok_marker in out), out[-600:]
        finally:
            cleanup_copy(c)

    wrongs = []
    for i, (rel, old, new) in enumerate(mutations):
        def w(ws, rel=rel, old=old, new=new):
            write_files(ws, reference)
            t = (ws / rel).read_text(encoding="utf-8")
            assert old in t, f"mutation anchor missing in {rel}: {old[:40]!r}"
            (ws / rel).write_text(t.replace(old, new, 1), encoding="utf-8", newline="\n")
        wrongs.append(w)
    wrongs.extend(extra_wrong)
    return Task(id=id, category=category, difficulty=difficulty, prompt=prompt, setup=setup, score=score,
                reference=apply_reference, wrong=wrongs, budget_s=budget_s, capabilities=capabilities)
