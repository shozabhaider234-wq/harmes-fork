"""Deterministic scorers for the static (history-based) questions. Ground truth lives only in this package (never in an agent workspace)."""
from __future__ import annotations

import json
import re
from pathlib import Path


def _norm(s) -> str:
    s = str(s).strip().strip("\"'`").casefold()
    s = re.sub(r"\s+", " ", s)
    return s.rstrip(".")


def _num(s):
    t = str(s).strip().replace(",", "").replace("$", "")
    return float(t) if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", t) else None


def _veq(a, b) -> bool:
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return abs(na - nb) < 1e-9
    return _norm(a) == _norm(b)


SCORER_VERSION = 2   # v2: "A, B, and C" / "A and B" parse like "A, B, C" (v1 counted the connective as part of the last item)


def _items(given: str) -> list[str]:
    """List items split on , ; newline, with the natural-language connective "and" / "&" between items removed."""
    given = re.sub(r"(?i)(?<=[\w)])\s+(?:and|&)\s+(?=[\w(])", ",", given)   # "A and B" -> "A,B"
    return [re.sub(r"(?i)^(?:and|&)\s+", "", x.strip()) for x in re.split(r"[;,\n]", given) if x.strip()]


def compare(given: str, q) -> bool:
    k, truth = q.kind, q.truth
    if k == "int":
        v = _num(given)
        return v is not None and int(round(v)) == int(truth) and abs(v - round(v)) < 1e-9
    if k == "set":
        got = sorted(_norm(x) for x in _items(given))
        return got == sorted(_norm(x) for x in truth)
    if k == "list":
        got = [_norm(x).lstrip("v") for x in _items(given)]
        return got == [_norm(x).lstrip("v") for x in truth]
    if k == "json":
        try:
            obj = json.loads(given)
        except Exception:
            return False
        return isinstance(obj, dict) and all(key in obj and _veq(obj[key], val) for key, val in truth.items())
    return _norm(given) == _norm(truth)


def score_static(q, ws: Path):
    p = Path(ws) / q.file
    if not p.exists():
        return False, f"{q.file} missing"
    given = p.read_text(encoding="utf-8", errors="replace").strip()
    ok = compare(given, q)
    low = given.casefold()
    # classify the failure for abstention analysis
    kind = "match" if ok else ("abstained" if low.startswith("unknown") else "wrong")
    return ok, f"{kind}: given={given[:90]!r}"


def write_answer(q, ws: Path, value) -> None:
    p = Path(ws) / q.file
    if isinstance(value, (dict, list)) and q.kind == "json":
        p.write_text(json.dumps(value), encoding="utf-8")
    elif isinstance(value, list):
        p.write_text(", ".join(map(str, value)), encoding="utf-8")
    else:
        p.write_text(str(value), encoding="utf-8")
