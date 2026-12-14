"""Bounded paging for memd_memory: exhaustive listing of structured records and continuation cursors.

Targeted recall (top-k, ranked, token budgeted) stays the default. When the agent has to collect *every* matching
record, ``list`` enumerates the stored records whose text contains the query terms. That is a deterministic scan of
the profile's own records (not a semantic guess), so it can state a total, return stable pages and say whether more
exist. It covers structured memory only: facts that were never extracted live in transcripts, which ``history`` pages.
"""
import base64
import hashlib
import json
import re
from datetime import datetime, timezone

DEFAULT_LIMIT = 25
MAX_LIMIT = 100
_TERM = re.compile(r"[\w#@./:+-]+", re.UNICODE)
_STOP = frozenset("a an and are as at be by for from has have how in is it of on or that the this to was were what when "
                  "where which who with all every any many much list me my our we us i you your".split())


class CursorError(ValueError):
    pass


def terms(query):
    """Lower-cased search terms: stop words are dropped unless the query is only stop words."""
    found = [t.strip(".:,;") for t in _TERM.findall((query or "").lower()) if t.strip(".:,;")]
    kept = [t for t in found if t not in _STOP]
    return kept or found


def _digest(*parts):
    return hashlib.sha1("\x1f".join(map(str, parts)).encode()).hexdigest()[:12]


def encode_cursor(kind, query, offset, fingerprint=""):
    body = {"k": kind, "q": _digest(kind, query), "o": int(offset), "f": fingerprint}
    return base64.urlsafe_b64encode(json.dumps(body, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(token, kind, query):
    """(offset, fingerprint) from a cursor made for this same query, else CursorError."""
    try:
        body = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if body["k"] != kind or body["q"] != _digest(kind, query):
            raise CursorError("cursor belongs to a different query or action; repeat the call without a cursor")
        return int(body["o"]), body.get("f", "")
    except CursorError:
        raise
    except Exception as error:
        raise CursorError("invalid cursor") from error


def clamp_limit(value, default=DEFAULT_LIMIT, maximum=MAX_LIMIT):
    try:
        return max(1, min(int(value), maximum)) if value is not None else default
    except (TypeError, ValueError):
        return default


def _alive(record, now):
    expires = record.get("expires_at")
    if not expires:
        return True
    try:
        return datetime.fromisoformat(expires.replace("Z", "+00:00")) > now
    except ValueError:
        return True


def _tokens(text):
    return {t.strip(".:,;") for t in _TERM.findall(text.lower())}


def matches(record, wanted, mode):
    """Whole-token match (so the term "1" never matches "100"); terms of 4+ characters also match a longer token
    that starts with them (plurals, possessives)."""
    tokens = _tokens(str(record.get("content", "")) + " " + " ".join(record.get("tags") or []))
    hit = [t in tokens or (len(t) >= 4 and any(k.startswith(t) for k in tokens)) for t in wanted]
    return all(hit) if mode == "all" else any(hit)


def list_page(records, query, *, mode="all", kind=None, include_superseded=False, limit=None, cursor=None,
              token_budget=1500, count_tokens=len, count_only=False):
    """One page of the records matching *query*, in a stable order (created_at, id).

    Returns the dict the model sees. ``total`` is the number of matching stored records (all pages);
    ``returned``/``has_more``/``next_cursor`` describe this page; ``truncated`` is True when the token budget, not
    the page size, ended the page. ``complete`` is only True when no more pages exist.
    """
    wanted = terms(query)
    if not wanted:
        raise ValueError("query needs at least one search term")
    if mode not in ("all", "any"):
        raise ValueError("match must be 'all' or 'any'")
    now = datetime.now(timezone.utc)
    pool = [r for r in records if _alive(r, now) and (include_superseded or not r.get("superseded_by"))
            and (kind is None or r.get("kind") == kind) and matches(r, wanted, mode)]
    pool.sort(key=lambda r: (str(r.get("created_at", "")), str(r.get("id", ""))))
    fingerprint = _digest(len(pool), pool[-1]["id"] if pool else "", max((str(r.get("updated_at", "")) for r in pool), default=""))
    offset, previous = (decode_cursor(cursor, "list", query + "|" + mode) if cursor else (0, ""))
    changed = bool(previous) and previous != fingerprint
    result = {"query_terms": wanted, "match": mode, "total": len(pool), "scope": "structured memory records only; "
              "details never saved as records are in chat history (action history)"}
    if not pool:
        # An empty AND over generic words proves nothing: show how many records hold each term so the next query can drop
        # the words that never occur (and never read this as "no such facts exist").
        everything = [r for r in records if _alive(r, now) and (include_superseded or not r.get("superseded_by"))]
        result["term_hits"] = {t: sum(matches(r, [t], "any") for r in everything) for t in wanted}
        result["note"] = ("No stored record contains " + ("all of " if mode == "all" else "any of ") + "these terms. term_hits counts the "
                          "records holding each term: retry with fewer or more specific terms, match=any, or search chat history. "
                          "This does not show the facts were never said.")
    if count_only:
        return {**result, "returned": 0, "has_more": False}
    limit = clamp_limit(limit)
    page, used = [], count_tokens(json.dumps(result))
    for record in pool[offset:offset + limit]:
        line = {"id": record["id"], "text": " ".join(str(record.get("content", "")).split())[:400], "kind": record.get("kind"),
                "recorded": str(record.get("created_at", ""))[:10], **({"source_ref": record["source_ref"]} if record.get("source_ref") else {})}
        cost = count_tokens(json.dumps(line, ensure_ascii=False))
        if page and used + cost > token_budget:
            break
        page.append(line)
        used += cost
    end = offset + len(page)
    has_more = end < len(pool)
    result.update(offset=offset, returned=len(page), records=page, has_more=has_more, complete=not has_more and offset == 0,
                  truncated=has_more and len(page) < limit,
                  next_cursor=encode_cursor("list", query + "|" + mode, end, fingerprint) if has_more else None)
    if changed:
        result["store_changed"] = "records changed since the previous page; totals may have shifted"
    if has_more:
        result["note"] = "More matching records exist: call again with next_cursor. Do not treat this page as the full set."
    return result
