"""Benchmark-only per-invocation usage tap. Identical for both arms; loaded via PYTHONPATH.

Wraps httpx at the transport boundary so EVERY model call made by any thread/subprocess of a
Hermes process (main loop, memory extraction, reconciliation, learning evaluators, compression,
title generation, subagents) is recorded, independent of Hermes's own accounting.
Logs only numeric usage + call-site names; never request/response bodies or credentials.
Enabled only when CX_USAGE_LOG is set. Never raises into the host.
"""
import json
import re
import os
import sys
import threading
import time

_LOG = os.environ.get("CX_USAGE_LOG")
_lock = threading.Lock()


def _write(rec):
    try:
        line = json.dumps(rec, separators=(",", ":")) + "\n"
        with _lock, open(_LOG, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:
        pass


def _callsite():
    try:
        names = []
        f = sys._getframe(3)
        while f and len(names) < 8:
            mod = f.f_globals.get("__name__", "")
            if not mod.startswith(("httpx", "httpcore", "openai", "anyio", "asyncio", "threading", "concurrent", "sitecustomize", "h11", "ssl")):
                names.append(f"{mod}.{f.f_code.co_name}")
            f = f.f_back
        return names
    except Exception:
        return []


def _find_usage(obj):
    """Return (model, usage_dict) from a Responses/ChatCompletions/Anthropic payload."""
    if not isinstance(obj, dict):
        return None, None
    resp = obj.get("response") if isinstance(obj.get("response"), dict) else obj
    usage = resp.get("usage") if isinstance(resp, dict) else None
    if isinstance(usage, dict):
        return resp.get("model"), usage
    return None, None


_MARKERS = {"procedures_injected": "Learned procedures that may apply", "prefetch_injected": "Memory matching this message",
            "compact_snapshot": "COMPACT MEMORY SNAPSHOT", "native_memory_block": "MEMORY (your personal notes",
            "rv_reconcile": "Memory review. Do not call any tool", "rv_memory": "consider saving to memory if appropriate",
            "rv_skill": "update the skill library", "rv_combined": "Review the conversation above and update two things",
            "summarizer": "SUMMARY_PREFIX_MARKER_NONE", "title_gen": "You name chat sessions"}


_EV = {"v": None}


def _evidence():
    if _EV["v"] is None:
        try:
            p = os.environ.get("CX_EVIDENCE")
            _EV["v"] = json.loads(open(p, encoding="utf-8").read()) if p else {}
        except Exception:
            _EV["v"] = {}
    return _EV["v"]


def _plain(item):
    """The strings of a request item, unescaped (json.dumps would turn quotes, newlines and non-ASCII into escapes that
    a plain gold phrase can never match)."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return "\n".join(_plain(v) for v in item.values())
    if isinstance(item, (list, tuple)):
        return "\n".join(_plain(v) for v in item)
    return ""


def _present(token, text):
    """Case-insensitive; short or identifier-like tokens (numbers, ids, settings) must stand alone so that `7`
    never matches `2026-07-17` or `17`."""
    t = token.lower().strip()
    if not t:
        return False
    if len(t) >= 12 and " " in t:
        return t in text
    return re.search(r"(?<![\w.-])" + re.escape(t) + r"(?![\w-]|\.\w)", text) is not None


def _req_meta(request):
    try:
        raw = request.content
        if not raw or len(raw) > 4_000_000:
            return {}
        text = raw.decode("utf-8", "ignore")
        obj = json.loads(text)
        tools = obj.get("tools") or []
        names = []
        for t in tools:
            if isinstance(t, dict):
                names.append(t.get("name") or (t.get("function") or {}).get("name"))
        head = obj.get("instructions")
        if not isinstance(head, str):
            msgs = obj.get("messages") or obj.get("input") or []
            head = ""
            for m in msgs:
                if isinstance(m, dict) and m.get("role") in ("system", "developer"):
                    c = m.get("content")
                    head = c if isinstance(c, str) else json.dumps(c)[:200]
                    break
        meta = {"req_head": (head or "")[:90], "req_model": obj.get("model"), "req_tools": [n for n in names if n], "req_reasoning": obj.get("reasoning"),
                "req_chars": len(text), "req_msgs": len(obj.get("input") or obj.get("messages") or [])}
        for k, m in _MARKERS.items():
            meta[k] = m in text
        ev = _evidence()
        if ev and meta.get("req_tools"):
            instr = head if isinstance(head, str) else ""
            tool_txt, conv_txt = [], []
            for it in (obj.get("input") or obj.get("messages") or []):
                if not isinstance(it, dict):
                    continue
                blob = _plain(it)
                if it.get("type") == "function_call_output" or it.get("role") == "tool":
                    tool_txt.append(blob)
                elif it.get("role") in ("user", "assistant", "system", "developer") or it.get("type") == "message":
                    conv_txt.append(blob)
            tool_txt, conv_txt = "\n".join(tool_txt).lower(), "\n".join(conv_txt).lower()
            instr = (instr or "").lower()
            for kind in ("gold", "distract"):
                toks = ev.get(kind) or []
                meta["ev_%s_instr" % kind] = [i for i, t in enumerate(toks) if _present(t, instr)]
                meta["ev_%s_tool" % kind] = [i for i, t in enumerate(toks) if _present(t, tool_txt)]
                meta["ev_%s_conv" % kind] = [i for i, t in enumerate(toks) if _present(t, conv_txt)]
        return meta
    except Exception:
        return {}


def _emit(url, status, t0, model, usage, streamed, extra=None):
    rec = {"ts": time.time(), "pid": os.getpid(), "tid": threading.get_ident(),
           "url": url.split("?")[0], "status": status, "latency_s": round(time.time() - t0, 3),
           "streamed": streamed, "tname": threading.current_thread().name, "model": model, "usage": usage, "callsite": _callsite()}
    if extra:
        rec.update(extra)
    _write(rec)


def _parse_sse(buf, state):
    # buf: text; scan data: lines for usage-bearing events
    for line in buf.splitlines():
        if line.startswith("data:") and '"usage"' in line:
            try:
                obj = json.loads(line[5:].strip())
            except Exception:
                continue
            m, u = _find_usage(obj)
            if u:
                state["model"], state["usage"] = m or state.get("model"), u


def _install():
    import httpx

    orig_send = httpx.Client.send

    def send(self, request, *a, **kw):
        t0 = time.time()
        url = str(request.url)
        meta = _req_meta(request) if request.method == "POST" else {}
        host_ok = any(h in url for h in ("chatgpt.com", "openai.com", "anthropic.com", "openrouter", "/v1/", "responses", "completions"))
        resp = orig_send(self, request, *a, **kw)
        if not host_ok or request.method != "POST":
            return resp
        try:
            ctype = resp.headers.get("content-type", "")
            if kw.get("stream") or "event-stream" in ctype:
                state = {}
                orig_iter = resp.iter_bytes
                done = {"v": False}

                def finish():
                    if not done["v"]:
                        done["v"] = True
                        _emit(url, resp.status_code, t0, state.get("model"), state.get("usage"), True, meta)

                def iter_bytes(*aa, **kk):
                    tail = ""
                    try:
                        for chunk in orig_iter(*aa, **kk):
                            try:
                                tail = (tail + chunk.decode("utf-8", "ignore"))
                                if "\n" in tail:
                                    head, _, tail = tail.rpartition("\n")
                                    _parse_sse(head, state)
                            except Exception:
                                pass
                            yield chunk
                    finally:
                        try:
                            _parse_sse(tail, state)
                        except Exception:
                            pass
                        finish()

                resp.iter_bytes = iter_bytes
            else:
                try:
                    body = resp.read() if not getattr(resp, "is_stream_consumed", False) else resp.content
                    obj = json.loads(body)
                    m, u = _find_usage(obj)
                except Exception:
                    m, u = None, None
                _emit(url, resp.status_code, t0, m, u, False, meta)
        except Exception:
            pass
        return resp

    httpx.Client.send = send

    orig_asend = httpx.AsyncClient.send

    async def asend(self, request, *a, **kw):
        t0 = time.time()
        url = str(request.url)
        meta = _req_meta(request) if request.method == "POST" else {}
        resp = await orig_asend(self, request, *a, **kw)
        if request.method != "POST" or not any(h in url for h in ("chatgpt.com", "openai.com", "anthropic.com", "openrouter", "/v1/")):
            return resp
        try:
            ctype = resp.headers.get("content-type", "")
            if kw.get("stream") or "event-stream" in ctype:
                state = {}
                orig_iter = resp.aiter_bytes

                async def aiter_bytes(*aa, **kk):
                    tail = ""
                    try:
                        async for chunk in orig_iter(*aa, **kk):
                            try:
                                tail = tail + chunk.decode("utf-8", "ignore")
                                if "\n" in tail:
                                    head, _, tail = tail.rpartition("\n")
                                    _parse_sse(head, state)
                            except Exception:
                                pass
                            yield chunk
                    finally:
                        try:
                            _parse_sse(tail, state)
                        except Exception:
                            pass
                        _emit(url, resp.status_code, t0, state.get("model"), state.get("usage"), True, meta)

                resp.aiter_bytes = aiter_bytes
            else:
                try:
                    obj = json.loads(await resp.aread())
                    m, u = _find_usage(obj)
                except Exception:
                    m, u = None, None
                _emit(url, resp.status_code, t0, m, u, False, meta)
        except Exception:
            pass
        return resp

    httpx.AsyncClient.send = asend


_DRAIN_PREFIXES = ("bg-review", "hermes-trajectory-learning", "hermes-learning", "memory-review")
_DRAIN_TIMEOUT = float(os.environ.get("CX_DRAIN_TIMEOUT", "300"))
_drained = {"v": False}


def _drain_review_jobs(deadline):
    """Execute durable memory-review jobs that were queued during CLI cleanup (single-query exit): the scheduler's thread pool is
    already closed at that point, so the job would otherwise stay queued and its cost would never be incurred. Uses the
    architecture's own claim/_execute path, synchronously on this thread. No-op for the original-Hermes arm (module absent)."""
    ran = []
    mod = sys.modules.get("agent.review_scheduler")
    if mod is None or not hasattr(mod, "SCHEDULER"):
        return [{"diag": "scheduler module absent"}]
    S = mod.SCHEDULER
    try:
        from agent.background_review import _BackgroundReviewRun
    except Exception:
        return ran
    # jobs this process already claimed whose pool submission failed during shutdown (future is still None)
    with S._lock:
        stuck = [(k, v) for k, v in S._active.items() if v[0] is None]
        by_key = {p.jobs.key: p for p in S._profiles.values()}
    ran.append({"diag": {"profiles": len(by_key), "active": len(S._active), "stuck": len(stuck), "thread": getattr(S._thread, "is_alive", lambda: None)()}})
    for (key, job_id), (_, run, _scope, _mode) in stuck:
        profile = by_key.get(key)
        if profile is None:
            continue
        try:
            job = profile.jobs.get(job_id, snapshot=True)
            if job is None:
                continue
            t0 = time.time()
            profile.context.copy().run(S._execute, profile, job, run)
            ran.append({"job": job_id, "seconds": round(time.time() - t0, 1), "claimed_by_shutdown": True})
        except Exception as exc:
            ran.append({"error": type(exc).__name__, "job": job_id})
    while time.time() < deadline:
        did = False
        with S._lock:
            profiles = list(S._profiles.values())
        for profile in profiles:
            try:
                job_id = profile.jobs.claim(S.owner)
                if job_id is None:
                    continue
                job = profile.jobs.get(job_id, snapshot=True)
                if job is None:
                    continue
                t0 = time.time()
                profile.context.copy().run(S._execute, profile, job, _BackgroundReviewRun())
                ran.append({"job": job_id, "seconds": round(time.time() - t0, 1)})
                did = True
            except Exception as exc:
                ran.append({"error": type(exc).__name__})
        if not did:
            break
    return ran


def _drain():
    _write({"ts": time.time(), "pid": os.getpid(), "event": "drain_enter"})
    """Join background memory/learning/review threads before exit so their model usage is
    captured and their work completes (identical for both arms). Bounded; logs what it waited for."""
    if _drained["v"]:
        return
    _drained["v"] = True
    try:
        t0 = time.time()
        waited = []
        deadline = t0 + _DRAIN_TIMEOUT
        me = threading.current_thread()
        while time.time() < deadline:
            live = [t for t in threading.enumerate()
                    if t is not me and t.is_alive() and t.name.startswith(_DRAIN_PREFIXES) and not t.name.endswith("-cancel") and t.name != "memory-review-scheduler"]
            if not live:
                break
            for t in live:
                if t.name not in waited:
                    waited.append(t.name)
                t.join(timeout=1.0)
        jobs = _drain_review_jobs(deadline)
        still = [t.name for t in threading.enumerate()
                 if t is not me and t.is_alive() and t.name.startswith(_DRAIN_PREFIXES) and not t.name.endswith("-cancel") and t.name != "memory-review-scheduler"]
        _write({"ts": time.time(), "pid": os.getpid(), "event": "drain", "waited_threads": waited,
                "waited_s": round(time.time() - t0, 2), "timed_out_threads": still, "review_jobs_run": jobs})
    except BaseException as exc:
        import traceback
        _write({"ts": time.time(), "pid": os.getpid(), "event": "drain_error", "error": repr(exc)[:300], "tb": traceback.format_exc()[-600:]})


_RV = os.environ.get("CX_REVIEW_LOG")


def _review_hook():
    """Benchmark diagnostics only (CX_REVIEW_LOG): what each reconciling review was shown, replied and what the store did with it."""
    import importlib.abc
    import importlib.util

    state = {"busy": False}

    def log(entry):
        try:
            with _lock, open(_RV, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def patch(mod):
        original = mod.apply

        def apply(agent, batch, reply):
            entry = {"ts": time.time(), "pid": os.getpid(), "session": getattr(agent, "session_id", None),
                     "messages": {i: t for i, (_, t) in batch.messages.items()},
                     "candidates": [[r["target"], r["kind"], r["content"]] for r in batch.memories.values()], "reply": str(reply)[:8000]}
            try:
                out = original(agent, batch, reply)
            except BaseException as exc:
                entry["exception"] = repr(exc)[:300]
                log(entry)
                raise
            entry.update(retry=out["retry"], invalid=[[why, op] for op, why in out["plan"]["invalid"]],
                         skipped=[[why, op] for op, why in out["plan"]["skipped"]],
                         outcomes=[[o["operation"], o["status"], o["target"], o["kind"], o["content"]] for o in out["outcomes"]])
            log(entry)
            return out

        mod.apply = apply

    class Finder(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name != "agent.review_reconcile" or state["busy"]:
                return None
            state["busy"] = True
            try:
                spec = importlib.util.find_spec(name)
            finally:
                state["busy"] = False
            if spec is None or spec.loader is None:
                return None
            original_exec = spec.loader.exec_module

            def exec_module(module):
                original_exec(module)
                patch(module)

            spec.loader.exec_module = exec_module
            return spec

    sys.meta_path.insert(0, Finder())


if _RV:
    try:
        _review_hook()
    except Exception:
        pass

if _LOG:
    try:
        _install()
        _write({"ts": time.time(), "pid": os.getpid(), "event": "start", "ppid": os.getppid(), "argv": [os.path.basename(a) for a in sys.argv[:3]], "exe": os.path.basename(sys.executable)})
        import atexit
        atexit.register(_drain)
        _orig_exit = os._exit

        def _exit(code):
            _write({"ts": time.time(), "pid": os.getpid(), "event": "os_exit_called", "code": code})
            _drain()
            _orig_exit(code)

        os._exit = _exit
    except Exception:
        pass
